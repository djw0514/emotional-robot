"""Use only isolated synthetic data to verify privacy and restore boundaries."""

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from conftest import conversation, send
from emotional_robot import cli
from emotional_robot.backup import backup_sqlite, copy_snapshot, manifest_path, restore_sqlite
from emotional_robot.db import make_database
from emotional_robot.ledger import replay_deletions
from emotional_robot.model_keys import KeyStoreError, KeyVersionConflict, ModelKeyStore
from emotional_robot.models import Message, User
from emotional_robot.security import token_digest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError


def test_database_exception_does_not_echo_message_content(system):
    app, _, _, _ = system
    marker = "sensitive-value-only-used-in-this-test"
    with pytest.raises(IntegrityError) as error, app.state.factory.begin() as session:
        session.add(
            Message(user_id="missing", conversation_id="missing", role="user", content=marker)
        )
    assert marker not in str(error.value)


def test_sqlite_backup_is_encrypted_and_requires_original_key(system, tmp_path):
    app, client, a, _ = system
    settings = app.state.settings
    marker = "synthetic-snapshot-marker"
    assert "event: completed" in send(client, a, conversation(client, a), marker).text
    backup = tmp_path / "before.erbackup"
    restored = tmp_path / "restored.db"
    assert backup_sqlite(settings, backup)["encrypted"]
    assert marker.encode() not in backup.read_bytes()
    assert not backup.read_bytes().startswith(b"SQLite format")
    assert not settings.model_key_file.exists()
    key = settings.backup_key_file
    if os.name == "posix":
        for file in (tmp_path / "test.db", key, settings.deletion_ledger_path, backup):
            assert file.stat().st_mode & 0o077 == 0
    key_bytes = key.read_bytes()
    assert len(key_bytes) == 32
    key.rename(key.with_suffix(".saved"))
    with pytest.raises(ValueError, match="missing"):
        restore_sqlite(settings, backup, restored)
    with pytest.raises(ValueError, match="missing"):
        backup_sqlite(settings, tmp_path / "lost.erbackup")
    assert not key.exists() and not restored.exists()
    key.write_bytes(b"x" * 32)
    with pytest.raises(ValueError, match="does not match"):
        restore_sqlite(settings, backup, restored)
    assert not restored.exists()
    key.write_bytes(key_bytes)
    restore_sqlite(settings, backup, restored)
    assert marker.encode() in restored.read_bytes()
    with pytest.raises(ValueError, match="Destination already exists"):
        restore_sqlite(settings, backup, restored)


def test_misconfigured_backup_never_writes_over_the_model_master_key(system, tmp_path):
    app, _, _, _ = system
    settings = app.state.settings.model_copy(
        update={"backup_key_file": app.state.settings.model_key_file}
    )
    with pytest.raises(ValueError, match="separate dedicated files"):
        backup_sqlite(settings, tmp_path / "snapshot.erbackup")
    assert not settings.model_key_file.exists()


def test_authentication_failure_never_publishes_a_plaintext_file(system, tmp_path):
    app, _, _, _ = system
    settings = app.state.settings
    backup = tmp_path / "snapshot.erbackup"
    output = tmp_path / "restore.db"
    backup_sqlite(settings, backup)
    binary = bytearray(backup.read_bytes())
    binary[-1] ^= 1
    backup.write_bytes(binary)
    with pytest.raises(ValueError, match="authentication failed"):
        restore_sqlite(settings, backup, output)
    assert not output.exists()
    assert not list(tmp_path.rglob("restore.db*"))


def test_unencrypted_v1_backup_can_still_be_restored(system, tmp_path):
    app, client, a, _ = system
    uid = client.get("/v1/me", headers=a).json()["id"]
    settings = app.state.settings
    legacy = tmp_path / "legacy.db"
    output = tmp_path / "restored.db"
    copy_snapshot(Path(settings.database_url.removeprefix("sqlite:///")), legacy)
    manifest_path(legacy).write_text(
        json.dumps({"format_version": 1, "ledger_id": app.state.ledger.ensure()}), encoding="utf8"
    )
    cli.change_token(app.state.factory, app.state.ledger, uid, revoke=True)
    assert restore_sqlite(settings, legacy, output)["replayed_deletions"] == 1
    assert not settings.backup_key_file.exists()
    engine, factory = make_database(f"sqlite:///{output}")
    try:
        with factory() as session:
            assert session.get(User, uid).token_hash != token_digest(a["Authorization"].split()[1])
    finally:
        engine.dispose()


@pytest.mark.parametrize("replace", [False, True])
def test_credential_replay_only_revokes_older_snapshots(system, tmp_path, replace):
    app, client, a, b = system
    settings = app.state.settings
    store = app.state.key_store
    uid = client.get("/v1/me", headers=a).json()["id"]
    other = client.get("/v1/me", headers=b).json()["id"]
    old, new, kept = map(SecretStr, ("mock-previous", "mock-replaced", "mock-unchanged"))
    store.save(uid, old)
    store.save(other, kept)
    before, after = tmp_path / "before.erbackup", tmp_path / "after.erbackup"
    backup_sqlite(settings, before)
    if replace:
        store.save(uid, new)
    else:
        store.delete(uid)
    backup_sqlite(settings, after)
    assert replay_deletions(app.state.factory, app.state.ledger) == 0
    assert store.get(uid) == (new if replace else None)
    events = app.state.ledger.events()
    assert len(events) == 1
    assert set(events[0]) == {"id", "user_id", "target", "kind"}
    assert "mock-" not in json.dumps(events)
    for backup in (before, after):
        restored = backup.with_suffix(".db")
        status = restore_sqlite(settings, backup, restored)
        assert status["replayed_deletions"] == int(backup == before)
        engine, factory = make_database(f"sqlite:///{restored}")
        try:
            restored_store = ModelKeyStore(
                factory, settings.model_key_file, ledger=app.state.ledger
            )
            assert replay_deletions(factory, app.state.ledger) == 0
            assert restored_store.get(uid) == (new if replace and backup == after else None)
            assert restored_store.get(other) == kept
        finally:
            engine.dispose()


def test_new_credential_survives_pending_revocation_after_rollback(system):
    app, client, a, _ = system
    uid = client.get("/v1/me", headers=a).json()["id"]
    ledger = app.state.ledger
    with pytest.raises(RuntimeError, match="rollback"), app.state.factory.begin() as session:
        ledger.record_credential(session, uid, "token")
        ledger.record_credential(session, uid, "model_key")
        raise RuntimeError("rollback")
    token = cli.change_token(app.state.factory, ledger, uid, revoke=False)
    key = SecretStr("mock-fresh")
    app.state.key_store.save(uid, key)
    assert replay_deletions(app.state.factory, ledger) == 0
    assert app.state.key_store.get(uid) == key
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {token}"}).is_success


def test_failed_credential_journal_does_not_claim_success(system, monkeypatch):
    app, client, a, _ = system
    uid = client.get("/v1/me", headers=a).json()["id"]
    store = app.state.key_store
    old = SecretStr("mock-previous")
    store.save(uid, old)

    def unavailable(event):
        raise sqlite3.OperationalError("storage unavailable")

    monkeypatch.setattr(app.state.ledger, "_append", unavailable)
    with pytest.raises(KeyStoreError, match="credential_journal_unavailable"):
        store.delete(uid)
    with pytest.raises(KeyStoreError, match="credential_journal_unavailable"):
        store.save(uid, SecretStr("mock-new"))
    assert store.get(uid) == old and store.version(uid) == 1


def test_rotate_revoke_and_reissue_are_account_scoped_and_durable(
    system, tmp_path, monkeypatch, capsys
):
    app, client, a, b = system
    settings = app.state.settings
    uid = client.get("/v1/me", headers=a).json()["id"]
    old = a["Authorization"].split()[1]
    before = tmp_path / "before.erbackup"
    after = tmp_path / "after.erbackup"
    backup_sqlite(settings, before)
    version = app.state.key_store.version(uid)
    monkeypatch.setattr(cli, "Settings", lambda: settings)

    def command(action):
        monkeypatch.setattr(sys, "argv", ["robot", action, "--user-id", uid])
        cli.main()
        return json.loads(capsys.readouterr().out)["token"]

    token = command("rotate-token")
    assert token and token != old
    assert client.get("/v1/me", headers=a).status_code == 401
    rotated = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/me", headers=rotated).json()["id"] == uid
    with pytest.raises(KeyVersionConflict):
        app.state.key_store.save(uid, SecretStr("mock-inflight"), expected_version=version)
    assert command("revoke-token") is None
    assert client.get("/v1/me", headers=rotated).status_code == 401
    latest = command("rotate-token")
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {latest}"}).is_success
    assert client.get("/v1/me", headers=b).is_success
    assert replay_deletions(app.state.factory, app.state.ledger) == 0
    backup_sqlite(settings, after)
    journal = json.dumps(app.state.ledger.events())
    for secret in (old, token, latest):
        assert secret not in journal and token_digest(secret) not in journal
    for backup in (before, after):
        output = backup.with_suffix(".db")
        restore_sqlite(settings, backup, output)
        engine, factory = make_database(f"sqlite:///{output}")
        try:
            assert replay_deletions(factory, app.state.ledger) == 0
            with factory() as session:
                digest = session.scalar(select(User.token_hash).where(User.id == uid))
                assert digest not in {token_digest(old), token_digest(token)}
                assert (digest == token_digest(latest)) == (backup == after)
        finally:
            engine.dispose()
