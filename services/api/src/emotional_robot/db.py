import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from .migrations.manager import migrate


def reserve_private_file(path: Path):
    """Use owner-only defaults for new SQLite files, preserving existing ACLs."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    os.close(handle)


def make_database(url: str, *, initialize=True):
    parsed = make_url(url)
    # SQLAlchemy includes bound values in exception strings unless explicitly
    # disabled. Those values may be chat text, memories or account credentials.
    options = {"pool_pre_ping": True, "hide_parameters": True}
    if parsed.get_backend_name() == "sqlite":
        options["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if parsed.database in (None, "", ":memory:"):
            options["poolclass"] = StaticPool
        elif not parsed.query.get("uri"):
            reserve_private_file(Path(parsed.database))
    engine = create_engine(url, **options)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def sqlite_options(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    if initialize:
        migrate(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)
