"""Durable deletion journal kept outside the application database and its snapshots."""

import json
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from sqlalchemy import delete, select, update

from .db import reserve_private_file
from .models import (
    ChatRun,
    DeletionReceipt,
    Memory,
    MemoryEmbedding,
    MemoryEvidence,
    MemoryVersion,
    Message,
    User,
    UserModelCredential,
    UserModelKeyVersion,
)


class DeletionLedger:
    def __init__(self, path):
        self.path = Path(path)

    def ensure(self):
        reserve_private_file(self.path)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS deletions (id TEXT PRIMARY KEY, created_at REAL NOT NULL, payload TEXT NOT NULL)"
            )
            db.execute(
                "INSERT OR IGNORE INTO metadata VALUES ('identity', ?)", (str(uuid.uuid4()),)
            )
            return db.execute("SELECT value FROM metadata WHERE key='identity'").fetchone()[0]

    def identity(self):
        if not self.path.is_file():
            raise RuntimeError("The original deletion ledger is required for restore")
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT value FROM metadata WHERE key='identity'").fetchone()[0]

    def record(self, user_id, memory_ids, source_ids, *, message_ids=None, conversation_ids=None):
        self.ensure()
        event = {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "memory_ids": sorted(memory_ids),
            "source_message_ids": sorted(source_ids),
        }
        if message_ids is not None:
            event.update(
                kind="messages",
                message_ids=sorted(message_ids),
                conversation_ids=sorted(conversation_ids or []),
            )
        self._append(event)
        return event["id"]

    def record_story(self, user_id, character_id, action, *, note_id=None, sources=()):
        self.ensure()
        event = {
            "id": str(uuid.uuid4()),
            "kind": "story",
            "user_id": user_id,
            "character_id": character_id,
            "action": action,
            "note_id": note_id,
            "source_message_ids": sorted(sources),
        }
        self._append(event)
        return event

    def record_credential(self, session, user_id, target, *, retire=True):
        """Fence older snapshots without copying either secret or its hash."""
        if retire:
            self.ensure()
            self._append(
                {
                    "id": str(uuid.uuid4()),
                    "kind": "credential",
                    "user_id": user_id,
                    "target": target,
                }
            )
        # A ledger append may survive a failed primary commit. Under the
        # user row lock, this explicit change supersedes any such older
        # revocations of the same credential, never those of another user.
        pending = {
            event["id"]
            for event in self.events()
            if event.get("kind") == "credential"
            and event["user_id"] == user_id
            and event["target"] == target
        }
        if pending:
            pending.difference_update(
                session.scalars(
                    select(DeletionReceipt.id).where(DeletionReceipt.user_id == user_id)
                )
            )
            session.add_all(DeletionReceipt(id=event_id, user_id=user_id) for event_id in pending)

    def _append(self, event):
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute(
                "INSERT INTO deletions VALUES (?, ?, ?)",
                (event["id"], time.time(), json.dumps(event)),
            )

    def events(self):
        if not self.path.exists():
            return []
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return [
                json.loads(row[0])
                for row in db.execute("SELECT payload FROM deletions ORDER BY created_at, id")
            ]


def invalidate_credential(session, user_id, target, *, new_token_hash=None):
    # Caller holds the account row lock. Invalidate stale streams and any
    # in-flight model key validation, including after rotating a login token.
    values = {"memory_epoch": User.memory_epoch + 1}
    if target == "token":
        values["token_hash"] = new_token_hash or secrets.token_hex(32)
    elif target == "model_key":
        session.execute(delete(UserModelCredential).where(UserModelCredential.user_id == user_id))
    else:
        raise ValueError("Unknown credential type in deletion ledger")
    session.execute(update(User).where(User.id == user_id).values(**values))
    version = session.get(UserModelKeyVersion, user_id)
    if version is None:
        session.add(UserModelKeyVersion(user_id=user_id, version=1))
    else:
        version.version += 1


def replay_deletions(factory, ledger):
    applied = 0
    for event in ledger.events():
        with factory.begin() as session:
            user_id = event["user_id"]
            if (
                session.execute(
                    update(User).where(User.id == user_id).values(memory_epoch=User.memory_epoch)
                ).rowcount
                != 1
            ):
                continue
            if event.get("kind") == "credential":
                if session.get(DeletionReceipt, event["id"]) is None:
                    invalidate_credential(session, user_id, event["target"])
                    session.add(DeletionReceipt(id=event["id"], user_id=user_id))
                    applied += 1
                continue
            if event.get("kind") == "story":
                from .story import apply_story_event

                applied += int(apply_story_event(session, event))
                continue
            ids = event["memory_ids"]
            if session.scalar(
                select(Memory.id).where(Memory.id.in_(ids), Memory.user_id != user_id)
            ):
                raise RuntimeError("Deletion journal ownership mismatch")
            fresh = session.get(DeletionReceipt, event["id"]) is None
            if event.get("kind") == "messages":
                from .message_deletion import apply_message_event

                apply_message_event(session, event, fresh=fresh)
                applied += int(fresh)
                continue
            session.execute(
                update(Memory)
                .where(Memory.id.in_(ids), Memory.user_id == user_id, Memory.status != "deleted")
                .values(status="deleted", revision=Memory.revision + 1)
            )
            session.execute(
                update(Memory)
                .where(Memory.id.in_(ids), Memory.user_id == user_id)
                .values(content="", source_message_id=None, pinned=False)
            )
            session.execute(delete(MemoryVersion).where(MemoryVersion.memory_id.in_(ids)))
            session.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id.in_(ids)))
            session.execute(delete(MemoryEvidence).where(MemoryEvidence.memory_id.in_(ids)))
            session.execute(
                update(Message)
                .where(Message.id.in_(event["source_message_ids"]), Message.user_id == user_id)
                .values(content="", memory_allowed=False, context_allowed=False)
            )
            if fresh:
                from .models import ConversationSummary, WebReference

                session.execute(delete(WebReference).where(WebReference.user_id == user_id))

                session.execute(
                    update(ConversationSummary)
                    .where(ConversationSummary.user_id == user_id)
                    .values(content="", status="invalidated", source_message_ids=[])
                )
                session.execute(
                    update(ChatRun)
                    .where(ChatRun.user_id == user_id)
                    .values(content="", memory_ids=[], status="invalidated", prompt_manifest={})
                )
                session.execute(
                    update(Message)
                    .where(Message.user_id == user_id, Message.role == "assistant")
                    .values(content="", context_allowed=False)
                )
                session.execute(
                    update(User)
                    .where(User.id == user_id)
                    .values(memory_epoch=User.memory_epoch + 1)
                )
                session.add(DeletionReceipt(id=event["id"], user_id=user_id))
                applied += 1
    return applied
