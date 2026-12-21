"""Check staged additions, or the complete Git index with --tracked.

Uses Git blobs only. Does not inspect working files or run external diff
drivers. A finding reports its location and category, never the source line.
"""

import argparse
import difflib
import json
import re
import subprocess
import sys

_PRIVATE_PATH = re.compile(
    r"(?:^|/)(?:data/(?:private|secrets)|infra/(?:private|secrets(?:-postgres)?)|"
    r"evals/results|backups|artifacts|refer|\.ssh|\.aws)(?:/|$)"
    r"|^apps/harmony/build-profile\.json5$"
    r"|(?:^|/)(?:local\.properties|refer\.txt|id_(?:rsa|dsa|ecdsa|ed25519).*|authorized_keys|known_hosts)$"
    r"|\.(?:pem|p12|pfx|jks|keystore|cer|p7b|csr|key|hap|hsp|app|log|kdbx)$"
    r"|\.(?:db|sqlite3?|erbackup)(?:[-.].*)?$",
    re.I,
)
_PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
    "access key": re.compile(
        r"(?<![\w-])(?:sk-[\w-]{20,}|gh[pousr]_\w{25,}|github_pat_\w{30,}|"
        r"(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{35}|xox[bpra]-[\w-]{20,}|"
        r"eyJ[\w-]{10,}\.[\w-]{12,}\.[\w-]{12,})",
        re.ASCII,
    ),
    "bearer token": re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{12,})"),
    "credential in URL": re.compile(r"""(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@"']+:([^/\s@"']{4,})@"""),
    "literal credential": re.compile(
        r"""(?i)(?:api[_-]?key|password|passwd|token|secret|access[_-]?key)"""
        r"""['"]?\s*[:=]\s*['"]([^'"\s]{8,})['"]"""
    ),
    "configuration credential": re.compile(
        r"""(?i)^\s*(?:export\s+)?[\w.-]*(?:api[_-]?key|password|passwd|token|secret)"""
        r"""\s*[:=]\s*([A-Za-z0-9_+./=!@-]{8,})\s*(?:#.*)?$"""
    ),
}

# Do not exempt entire tests, documentation or sample configuration files.
_EXAMPLES = {
    "local-demo-change-me",
    "test-password",
    "test-only",
    "test-secret-not-real",
    "sk-global-env-key-must-not-be-used",
    "sk-example-credential-must-never-be-context-metadata",
    "test-connection-token",
    "old-account-token",
    "not-for-LAN",
    "test-key-not-real",
    "another-test-key",
    "own-token",
    "account-a",
    "account-b",
    "account-1",
    "account-2",
    "check-secret",
    "synthetic",
}
_TEST_VALUE = re.compile(r"(?:sk-)?(?:synthetic|mock|fake)-[a-z-]+")


def private_path(path: str) -> bool:
    path = path.replace("\\", "/").lower()
    name = path.rsplit("/", 1)[-1]
    return (
        name == ".env"
        or (name.startswith(".env.") and name != ".env.example")
        or bool(_PRIVATE_PATH.search(path))
    )


def detect(path: str, line: str) -> str | None:
    for category, pattern in _PATTERNS.items():
        for match in pattern.finditer(line):
            value = match[1] if match.lastindex else match[0]
            if path == "infra/init-postgres.sh" and value == "app_password":
                continue  # psql variable name, not a literal password
            if value in _EXAMPLES or value.startswith(("$", "<")):
                continue
            if path.startswith(("tests/", "scripts/test-")) and _TEST_VALUE.fullmatch(value):
                continue
            return category
    return None


def _git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def _entries(tracked: bool):
    """Yield path, previous blob (if any), staged blob, with NUL-safe paths."""
    if tracked:
        records = _git("ls-files", "--stage", "--full-name", "-z")
        for record in records.split(b"\0")[:-1]:
            meta, path = record.split(b"\t", 1)
            mode, oid, stage = meta.split()
            if stage != b"0":
                raise ValueError("conflicted index")
            if mode != b"160000":  # submodule
                yield path, None, oid
        return
    records = _git(
        "diff",
        "--cached",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--diff-filter=ACMTU",
        "-z",
    ).split(b"\0")
    for meta, path in zip(records[0:-1:2], records[1:-1:2], strict=True):
        _, new_mode, before, after, change = meta.split()
        if change == b"U":
            raise ValueError("conflicted index")
        if new_mode != b"160000":
            yield path, before if change == b"M" else None, after


def _blob(proc, oid):
    proc.stdin.write(oid + b"\n")
    proc.stdin.flush()
    actual, kind, size = proc.stdout.readline().split()
    if actual != oid or kind != b"blob":
        raise ValueError("unavailable blob")
    data = proc.stdout.read(int(size))
    if len(data) != int(size) or proc.stdout.read(1) != b"\n":
        raise ValueError("truncated blob")
    return data


def additions(old: bytes, new: bytes):
    if b"\0" in new:
        return
    current = new.splitlines()
    if not old:
        yield from enumerate(current, 1)
        return
    diff = difflib.SequenceMatcher(None, old.splitlines(), current)
    for op, _, _, first, last in diff.get_opcodes():
        if op in ("insert", "replace"):
            for i in range(first, last):
                yield i + 1, current[i]


def check(tracked: bool) -> int:
    count = 0
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        for name, before, after in _entries(tracked):
            path = name.decode("utf-8", "replace")
            display = json.dumps(path) if not detect(path, path) else '"[redacted path]"'
            if private_path(path):
                print(f"{display}  private file or signing material", file=sys.stderr)
                count += 1
                continue
            old = _blob(proc, before) if before else b""
            new = _blob(proc, after)
            for number, raw in additions(old, new):
                category = detect(path, raw.decode("utf-8", "replace"))
                if category:
                    print(f"{display} line {number}  {category}", file=sys.stderr)
                    count += 1
    if proc.returncode:
        raise ValueError("Git object read failed")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracked", action="store_true", help="check all indexed files")
    args = parser.parse_args()
    try:
        count = check(args.tracked)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Privacy check incomplete. Check the Git index and repository.", file=sys.stderr)
        return 2
    if count:
        print(f"Review {count} privacy finding(s) before publishing.", file=sys.stderr)
        return 1
    print("Privacy check passed for " + ("indexed files." if args.tracked else "staged additions."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
