from alembic import command
from alembic.migration import MigrationContext
from emotional_robot.db import make_database
from emotional_robot.memory import add_memory
from emotional_robot.migrations.manager import config_for, migrate
from emotional_robot.models import ChatRun, Conversation, ConversationSummary, Memory, Message, Task
from emotional_robot.security import issue_user
from sqlalchemy import inspect, select, text


def test_legacy_adoption_preserves_data(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'old.db'}", initialize=False)
    migrate(engine, "0001_baseline")
    with factory.begin() as session:
        user, _ = issue_user(session, "旧用户")
        memory = add_memory(session, user.id, content="旧版本的记忆")
        mid = memory.id
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE alembic_version")
    assert migrate(engine) == "0009_web_references"
    assert migrate(engine) == "0009_web_references"
    with factory() as session:
        assert session.get(Memory, mid).content == "旧版本的记忆"
    assert "memory_embeddings" in inspect(engine).get_table_names()
    engine.dispose()


def test_unknown_unversioned_schema_is_not_stamped(tmp_path):
    import pytest

    engine, _ = make_database(f"sqlite:///{tmp_path / 'other.db'}", initialize=False)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO unrelated VALUES (42)"))
    with pytest.raises(RuntimeError, match="not the supported baseline"):
        migrate(engine)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT id FROM unrelated")) == 42
        assert "alembic_version" not in inspect(conn).get_table_names()
    engine.dispose()


def test_v7_adds_only_query_indexes_and_can_return_to_v6(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'v6.db'}", initialize=False)
    expected = {
        (model.__tablename__, index.name): [column.name for column in index.columns]
        for model in (Message, ConversationSummary, ChatRun, Task)
        for index in model.__table__.indexes
        if len(index.columns) > 1
    }
    assert len(expected) == 5

    def indexes():
        inspector = inspect(engine)
        return {
            (table, row["name"]): row["column_names"]
            for table in {name for name, _ in expected}
            for row in inspector.get_indexes(table)
        }

    try:
        v6 = "0006_character_preset_receipts"
        migrate(engine, v6)
        before = indexes()
        with factory.begin() as session:
            user, _ = issue_user(session, "升级测试")
            chat = Conversation(user_id=user.id)
            session.add(chat)
            session.flush()
            session.add(
                Message(user_id=user.id, conversation_id=chat.id, role="user", content="保留")
            )
            session.add(Task(user_id=user.id, kind="extract", dedupe_key="before-upgrade"))
        assert migrate(engine, "0007_chat_task_indexes") == "0007_chat_task_indexes"
        assert indexes() == before | expected
        with engine.begin() as connection:
            command.downgrade(config_for(connection), v6)
        assert indexes() == before
        assert migrate(engine, "0007_chat_task_indexes") == "0007_chat_task_indexes"
        with factory() as session:
            assert session.scalar(select(Message.content)) == "保留"
            assert session.scalar(select(Task.status)) == "pending"
    finally:
        engine.dispose()


def test_v8_preserves_chats_and_excludes_unsuccessful_roleplay_attempts(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'v7.db'}", initialize=False)
    try:
        v7 = "0007_chat_task_indexes"
        migrate(engine, v7)
        with factory.begin() as session:
            user, _ = issue_user(session, "升级剧情测试")
            for mode in ("roleplay", "companion"):
                chat = Conversation(user_id=user.id, mode=mode)
                session.add(chat)
                session.flush()
                for status in ("failed", "cancelled", "running", "interrupted", "completed"):
                    message = Message(
                        user_id=user.id,
                        conversation_id=chat.id,
                        role="user",
                        content=f"{mode}-{status}",
                    )
                    session.add(message)
                    session.flush()
                    session.add(
                        ChatRun(
                            user_id=user.id,
                            conversation_id=chat.id,
                            client_id=status,
                            status=status,
                            memory_epoch=0,
                            user_message_id=message.id,
                        )
                    )
        assert migrate(engine, "0008_story") == "0008_story"
        tables = {"story_settings", "story_turns", "story_notes"}
        assert tables <= set(inspect(engine).get_table_names())
        assert any(
            i["name"] == "ix_conversations_history"
            for i in inspect(engine).get_indexes("conversations")
        )
        with factory() as session:
            rows = session.scalars(select(Message)).all()
            assert len(rows) == 10
            assert {m.content for m in rows if not m.context_allowed} == {
                "roleplay-failed",
                "roleplay-cancelled",
                "roleplay-running",
                "roleplay-interrupted",
            }
        with engine.begin() as connection:
            command.downgrade(config_for(connection), v7)
        assert not tables.intersection(inspect(engine).get_table_names())
        assert migrate(engine, "0008_story") == "0008_story"
        with factory() as session:
            assert len(session.scalars(select(Message)).all()) == 10
    finally:
        engine.dispose()


def test_v9_migrates_an_existing_chat_and_keeps_it_when_dropping_references(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'web.db'}", initialize=False)
    try:
        migrate(engine, "0008_story")
        with factory.begin() as session:
            user, _ = issue_user(session, "搜索升级测试")
            chat = Conversation(user_id=user.id)
            session.add(chat)
            session.flush()
            session.add(
                Message(
                    user_id=user.id, conversation_id=chat.id, role="user", content="升级前的会话"
                )
            )
        assert migrate(engine) == "0009_web_references"
        assert "web_references" in inspect(engine).get_table_names()
        with engine.begin() as connection:
            command.downgrade(config_for(connection), "0008_story")
        assert "web_references" not in inspect(engine).get_table_names()
        assert migrate(engine) == "0009_web_references"
        with factory() as session:
            assert session.scalar(select(Message.content)) == "升级前的会话"
    finally:
        engine.dispose()


def test_vector_migration_can_roll_back_without_losing_memories(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'rollback.db'}")
    with factory.begin() as session:
        user, _ = issue_user(session, "用户")
        add_memory(session, user.id, content="不能丢失")
    with engine.begin() as conn:
        command.downgrade(config_for(conn), "0001_baseline")
        assert MigrationContext.configure(conn).get_current_revision() == "0001_baseline"
    with factory() as session:
        assert session.scalar(select(Memory.content)) == "不能丢失"
    migrate(engine)
    engine.dispose()
