"""Synthetic index records and temporary Git blobs only."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "check_staged_privacy", Path(__file__).resolve().parents[1] / "scripts/check_staged_privacy.py"
)
scanner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scanner)


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "app/.env.local",
        "data/private/users.json",
        "infra/private/token.txt",
        "infra/secrets-postgres/password",
        "data/secrets/backup",
        "apps/harmony/build-profile.json5",
        "user.P12",
        "release.hap",
        "memory.sqlite-wal",
        "backup.erbackup.manifest.json",
        "evals/results/report.json",
    ],
)
def test_protected_path(path):
    assert scanner.private_path(path)


def test_starter_and_template_placeholders_but_no_blanket_exemption():
    assert not scanner.private_path("apps/harmony/entry/build-profile.json5")
    assert not scanner.private_path(".env.example")
    assert not scanner.detect(".env.example", "ROBOT_DEMO_TOKEN=local-demo-change-me")
    assert not scanner.detect("tests/sample.py", "api_key='synthetic-sample'")
    sample = "sk-" + "A" * 32
    for path in (".env.example", "tests/sample.py", "README.md"):
        assert scanner.detect(path, sample)


@pytest.mark.parametrize(
    "line",
    [
        "ghp_" + "x" * 36,
        "Bearer " + "x" * 43,
        "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        "postgresql+psycopg://name:" + "a" * 10 + "@localhost/db",
        ' "api_key": "' + "b" * 32 + '"',
        "ROBOT_POSTGRES_PASSWORD=" + "p" * 15,
        "ROBOT_DEMO_TOKEN=" + "q" * 43,
    ],
)
def test_common_credentials(line):
    assert scanner.detect("src/sample.py", line)


def test_added_lines_only():
    assert list(scanner.additions(b"a\nb\nc\nd", b"new\na\nc\nreplace")) == [
        (1, b"new"),
        (4, b"replace"),
    ]
    assert list(scanner.additions(b"old", b"")) == []
    assert list(scanner.additions(b"", b"\0binary")) == []


def test_index_and_tracked_modes_redact_output(tmp_path, monkeypatch, capsys):
    # No staging or commits. Read two throwaway Git objects via the production
    # batch reader and model both index formats, including spaces and tabs.
    for name in os.environ.copy():
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "--quiet", "--bare"], check=True)

    def blob(data):
        return subprocess.check_output(["git", "hash-object", "-w", "--stdin"], input=data).strip()

    old_value = b"ghp_" + b"o" * 36
    added = b"sk-" + b"a" * 32
    old = blob(old_value + b"\n")
    new = blob(old_value + b"\n" + added + b"\n")
    name = b"with space\tname.txt"
    (tmp_path / "untracked.txt").write_bytes(old_value)
    zeros = b"0" * len(old)

    def read_git(*args):
        if args[0] == "diff":
            return b":100644 100644 " + old + b" " + new + b" M\0" + name + b"\0"
        assert args[0] == "ls-files"
        # The credential file is blocked before opening it. Its placeholder
        # object ID deliberately cannot resolve to a blob.
        return b"100644 " + new + b" 0\t" + name + b"\0" + b"100644 " + zeros + b" 0\t.env\0"

    monkeypatch.setattr(scanner, "_git", read_git)
    for tracked, expected in ((False, 1), (True, 3)):
        assert scanner.check(tracked) == expected
        out = capsys.readouterr().err
        assert "line 2" in out and ("line 1" in out) == tracked
        assert old_value.decode() not in out and added.decode() not in out
        assert "untracked" not in out and (".env" in out) == tracked


@pytest.mark.parametrize("code", [0, 1, 2])
def test_cli_exit_codes(monkeypatch, code, capsys):
    def fake(tracked):
        assert tracked
        if code == 2:
            raise ValueError("untrusted Git output")
        return code

    monkeypatch.setattr(sys, "argv", ["check_staged_privacy.py", "--tracked"])
    monkeypatch.setattr(scanner, "check", fake)
    assert scanner.main() == code
    assert "untrusted Git output" not in capsys.readouterr().err
