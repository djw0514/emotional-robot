"""Private SQLite snapshots with an independent key and deletion-ledger replay."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy.engine import make_url

from .db import make_database
from .ledger import DeletionLedger, replay_deletions


def manifest_path(path):
    return Path(str(path) + ".manifest.json")


def _new_file(path):
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def _destination(path, ledger):
    output = Path(path).absolute()
    if output.resolve() == ledger.path.resolve():
        raise ValueError("Destination must not overwrite the deletion ledger")
    # Never open an old database's journal beside a restored copy.
    if any(
        os.path.lexists(str(output) + suffix)
        for suffix in ("", ".manifest.json", "-shm", "-wal", "-journal")
    ):
        raise ValueError("Destination already exists; select a new file")
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return output


def copy_snapshot(source, destination):
    source, destination = Path(source).resolve(), Path(destination).absolute()
    if not source.is_file() or source == destination:
        raise ValueError("Backup source must be an existing separate database")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as reader:
        if reader.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Source database integrity check failed")
        with _new_file(destination):
            pass
        with closing(sqlite3.connect(destination)) as writer:
            reader.backup(writer)
            writer.execute("PRAGMA journal_mode=DELETE")


def _backup_key(settings, ledger, output, *, create=False):
    path = settings.backup_key_file or ledger.path.parent / ".keys" / "backup.key"
    if path.resolve() in {
        settings.model_key_file.resolve(),
        output.resolve(),
        manifest_path(output).resolve(),
    }:
        raise ValueError("Keep backup and model encryption keys in separate dedicated files")
    # Don't create a replacement for a lost backup key. The ledger records
    # only a fingerprint, never the key material.
    with closing(sqlite3.connect(ledger.path, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        bound = db.execute("SELECT value FROM metadata WHERE key='backup_key_id'").fetchone()
        if create and not bound and not path.exists():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with _new_file(path) as stream:
                stream.write(os.urandom(32))
                stream.flush()
                os.fsync(stream.fileno())
        if not path.is_file() or path.stat().st_size != 32:
            raise ValueError("The original SQLite backup key is missing or invalid")
        key = path.read_bytes()
        key_id = hashlib.sha256(key).hexdigest()
        if bound:
            if bound[0] != key_id:
                raise ValueError("The SQLite backup key does not match this ledger")
        elif create:
            db.execute("INSERT INTO metadata VALUES ('backup_key_id', ?)", (key_id,))
        return key


def _transform(source, destination, operation, ledger_id):
    # Streaming AES-256-GCM keeps memory bounded on small hosts. Bind each
    # snapshot to its original ledger, even if someone changes the manifest.
    operation.authenticate_additional_data(f"robot/sqlite/v2/{ledger_id}".encode())
    with source.open("rb") as reader, _new_file(destination) as writer:
        while chunk := reader.read(1024 * 1024):
            writer.write(operation.update(chunk))
        writer.write(operation.finalize())
        writer.flush()
        os.fsync(writer.fileno())


def backup_sqlite(settings, output):
    url = make_url(settings.database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("This backup command supports file-based SQLite only")
    source = Path(url.database).resolve()
    if not source.is_file():
        raise ValueError("Backup source must be an existing separate database")
    ledger = DeletionLedger(settings.deletion_ledger_path)
    output = _destination(output, ledger)
    identity = ledger.ensure()
    key = _backup_key(settings, ledger, output, create=True)
    nonce = os.urandom(12)
    encryptor = Cipher(algorithms.AES256(key), modes.GCM(nonce)).encryptor()
    # Plaintext staging stays on the source volume, away from backup storage.
    with TemporaryDirectory(dir=source.parent) as staging:
        plain = Path(staging) / "snapshot.db"
        copy_snapshot(source, plain)
        _transform(plain, output, encryptor, identity)
    manifest = {
        "format_version": 2,
        "ledger_id": identity,
        "requires_deletion_ledger": True,
        "nonce": nonce.hex(),
        "tag": encryptor.tag.hex(),
    }
    with _new_file(manifest_path(output)) as stream:
        stream.write(json.dumps(manifest).encode())
        stream.flush()
        os.fsync(stream.fileno())
    return {"backup": str(output), "ledger_id": identity, "encrypted": True}


def restore_sqlite(settings, backup, output):
    ledger = DeletionLedger(settings.deletion_ledger_path)
    with manifest_path(backup).open(encoding="utf-8") as file:
        manifest = json.load(file)
    identity = ledger.identity()
    if manifest.get("format_version") not in (1, 2) or manifest.get("ledger_id") != identity:
        raise ValueError("The matching original deletion ledger is required")
    output = _destination(output, ledger)
    # Never expose a partially authenticated or unreplayed DB at the requested path.
    with TemporaryDirectory(dir=output.parent) as staging:
        db = Path(staging) / "restore.db"
        if manifest["format_version"] == 1:
            copy_snapshot(backup, db)
        else:
            key = _backup_key(settings, ledger, output)
            try:
                nonce = bytes.fromhex(manifest["nonce"])
                tag = bytes.fromhex(manifest["tag"])
                decryptor = Cipher(algorithms.AES256(key), modes.GCM(nonce, tag)).decryptor()
                _transform(Path(backup), db, decryptor, identity)
            except (InvalidTag, ValueError, KeyError, TypeError) as exc:
                raise ValueError("SQLite backup authentication failed") from exc
        engine, factory = make_database("sqlite:///" + str(db))
        try:
            applied = replay_deletions(factory, ledger)
        finally:
            engine.dispose()
        with closing(sqlite3.connect(db)) as conn:
            if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
                raise RuntimeError("Cannot finalize restored database")
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Restored database integrity check failed")
        # The private staging directory and destination are on the same volume.
        # A hard link atomically publishes without replacing an existing file.
        os.link(db, output)
    return {"database": str(output), "replayed_deletions": applied}
