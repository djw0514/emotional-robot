import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from sqlalchemy import select, update

from .ledger import DeletionLedger
from .models import User, UserModelCredential, UserModelKeyVersion


class KeyStoreError(Exception):
    pass


class KeyVersionConflict(KeyStoreError):
    pass


class ModelKeyStore:
    def __init__(self, factory, path: Path, *, ledger: DeletionLedger):
        self.factory = factory
        self.path = path
        self.ledger = ledger
        self.lock = threading.Lock()

    def _record_change(self, session, user_id, *, retire=True):
        try:
            self.ledger.record_credential(session, user_id, "model_key", retire=retire)
        except (OSError, sqlite3.Error) as exc:
            raise KeyStoreError("credential_journal_unavailable") from exc
        if retire:
            session.execute(
                update(User).where(User.id == user_id).values(memory_epoch=User.memory_epoch + 1)
            )

    def configured(self, user_id: str) -> bool:
        with self.factory() as session:
            return session.get(UserModelCredential, user_id) is not None

    def version(self, user_id: str) -> int:
        with self.factory() as session:
            row = session.get(UserModelKeyVersion, user_id)
            return row.version if row is not None else 0

    @staticmethod
    def _locked_version(session, user_id: str):
        # Lock an existing owner row on both SQLite and PostgreSQL. A credential
        # may not exist yet, or may have been removed while verification awaited.
        session.execute(
            update(User).where(User.id == user_id).values(memory_epoch=User.memory_epoch)
        )
        row = session.get(UserModelKeyVersion, user_id)
        if row is None:
            row = UserModelKeyVersion(user_id=user_id, version=0)
            session.add(row)
        return row

    def cipher(self, *, create=False) -> Fernet:
        with self.lock:
            if create and not self.path.exists():
                with self.factory() as session:
                    if session.scalar(select(UserModelCredential.user_id).limit(1)):
                        raise KeyStoreError("encryption_key_missing")
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                try:
                    descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    pass
                else:
                    with os.fdopen(descriptor, "wb") as output:
                        output.write(Fernet.generate_key())
                        output.flush()
                        os.fsync(output.fileno())
            try:
                return Fernet(self.path.read_bytes())
            except (OSError, ValueError) as exc:
                raise KeyStoreError("encryption_key_unavailable") from exc

    def get(self, user_id: str) -> SecretStr | None:
        with self.factory() as session:
            row = session.get(UserModelCredential, user_id)
            if row is None:
                return None
            encrypted = row.encrypted_key
        try:
            value = json.loads(self.cipher().decrypt(encrypted.encode()))
            # Binding the owner inside authenticated ciphertext prevents row swaps.
            if value["user_id"] != user_id:
                raise KeyStoreError("credential_owner_mismatch")
            return SecretStr(value["api_key"])
        except (InvalidToken, ValueError, KeyError, TypeError) as exc:
            raise KeyStoreError("credential_unreadable") from exc

    def save(self, user_id: str, key: SecretStr, *, expected_version: int | None = None):
        value = json.dumps({"user_id": user_id, "api_key": key.get_secret_value()}).encode()
        encrypted = self.cipher(create=True).encrypt(value).decode()
        with self.factory.begin() as session:
            revision = self._locked_version(session, user_id)
            if expected_version is not None and revision.version != expected_version:
                raise KeyVersionConflict("model_key_changed")
            row = session.get(UserModelCredential, user_id)
            self._record_change(session, user_id, retire=row is not None)
            if row is None:
                session.add(UserModelCredential(user_id=user_id, encrypted_key=encrypted))
            else:
                row.encrypted_key = encrypted
                row.updated_at = time.time()
            revision.version += 1

    def delete(self, user_id: str, *, expected_version: int | None = None):
        with self.factory.begin() as session:
            revision = self._locked_version(session, user_id)
            if expected_version is not None and revision.version != expected_version:
                raise KeyVersionConflict("model_key_changed")
            self._record_change(session, user_id)
            row = session.get(UserModelCredential, user_id)
            if row:
                session.delete(row)
            # Keep this tombstone even when no key existed. Otherwise an older
            # in-flight verification could restore a key after DELETE succeeds.
            revision.version += 1
