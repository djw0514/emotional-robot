import argparse
import asyncio
import json
import secrets

import uvicorn
from sqlalchemy import select, update

from .backup import backup_sqlite, restore_sqlite
from .config import Settings
from .db import make_database
from .embeddings import Embedder, make_embedder
from .ledger import DeletionLedger, invalidate_credential
from .migrations.manager import migrate
from .model_check import check_model
from .models import Memory, User
from .retrieval import queue_index
from .security import issue_user, token_digest


def change_token(factory, ledger, user_id: str, *, revoke: bool):
    """Operator-only. A revocation disables all devices using this account."""
    token = None if revoke else secrets.token_urlsafe(32)
    with factory.begin() as session:
        locked = session.execute(
            update(User)
            .where(User.id == user_id, User.is_demo.is_(False))
            .values(memory_epoch=User.memory_epoch)
        )
        if locked.rowcount != 1:
            raise ValueError("Select an existing non-demo user ID")
        ledger.record_credential(session, user_id, "token")
        invalidate_credential(
            session, user_id, "token", new_token_hash=token_digest(token) if token else None
        )
    return token


def main():
    parser = argparse.ArgumentParser(prog="robot")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    user = commands.add_parser("create-user")
    user.add_argument("--name", required=True)
    for command in ("rotate-token", "revoke-token"):
        token_cmd = commands.add_parser(command, help="Invalidate the account token on all devices")
        token_cmd.add_argument("--user-id", required=True, help="Non-demo account ID")
    commands.add_parser("migrate")
    commands.add_parser("prepare-model")
    commands.add_parser("check-model", help="Probe model streaming and extraction (two API calls)")
    commands.add_parser("reindex")
    backup = commands.add_parser("backup")
    backup.add_argument("--output", required=True)
    restore = commands.add_parser("restore")
    restore.add_argument("--backup", required=True)
    restore.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.command == "check-model":
        result = asyncio.run(check_model(Settings()))
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(0 if result["ok"] else 1)
    elif args.command == "serve":
        uvicorn.run(
            "emotional_robot.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            access_log=False,
        )
    elif args.command == "backup":
        print(json.dumps(backup_sqlite(Settings(), args.output)))
    elif args.command == "restore":
        print(json.dumps(restore_sqlite(Settings(), args.backup, args.output)))
    elif args.command == "prepare-model":
        settings = Settings().model_copy(update={"embedding_provider": "local"})
        model = Embedder(settings, allow_download=True)
        vector = model.query("验证中文记忆模型")
        print(
            json.dumps(
                {"model": settings.embedding_model, "dimensions": len(vector), "ready": True}
            )
        )
    elif args.command in {"rotate-token", "revoke-token"}:
        settings = Settings()
        engine, factory = make_database(settings.database_url)
        try:
            token = change_token(
                factory,
                DeletionLedger(settings.deletion_ledger_path),
                args.user_id,
                revoke=args.command == "revoke-token",
            )
            print(json.dumps({"user_id": args.user_id, "token": token}))
        finally:
            engine.dispose()
    elif args.command in {"migrate", "reindex"}:
        settings = Settings()
        engine, factory = make_database(settings.database_url, initialize=False)
        try:
            revision = migrate(engine)
            count = 0
            if args.command == "reindex":
                embedder = make_embedder(settings)
                if not embedder:
                    raise ValueError("Enable an embedding provider before reindexing")
                with factory.begin() as session:
                    for item in session.scalars(select(Memory).where(Memory.status == "active")):
                        queue_index(session, item, embedder.model_id, force=True)
                        count += 1
            print(json.dumps({"revision": revision, "memories_considered": count}))
        finally:
            engine.dispose()
    else:
        engine, factory = make_database(Settings().database_url)
        with factory.begin() as session:
            user, token = issue_user(session, args.name)
            print(json.dumps({"user_id": user.id, "token": token}, ensure_ascii=False))
        engine.dispose()


if __name__ == "__main__":
    main()
