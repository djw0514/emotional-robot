import pytest
from emotional_robot.characters import delete_character, ensure_user_characters, get_context_epoch
from emotional_robot.db import make_database
from emotional_robot.migrations.manager import migrate
from emotional_robot.models import (
    Character,
    CharacterPresetReceipt,
    CharacterVersion,
    CharacterWorldbook,
    ContextVersion,
    Conversation,
    Memory,
    User,
    Worldbook,
    WorldbookEntry,
)
from emotional_robot.security import issue_user
from sqlalchemy import func, select


@pytest.fixture
def preset_database(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'presets.db'}")
    try:
        yield engine, factory
    finally:
        engine.dispose()


def preset_cards(session, uid):
    return {
        row.preset_key: row
        for row in session.scalars(select(Character).where(Character.user_id == uid))
        if row.preset_key
    }


def installation_counts(session):
    return tuple(
        session.scalar(select(func.count()).select_from(model))
        for model in (
            Character,
            CharacterVersion,
            Worldbook,
            WorldbookEntry,
            CharacterWorldbook,
            CharacterPresetReceipt,
        )
    )


def test_new_users_receive_independent_starters_with_one_default_and_idempotent_install(
    preset_database,
):
    _, factory = preset_database
    with factory.begin() as session:
        a, _ = issue_user(session, "甲")
        b, _ = issue_user(session, "乙")
        ensure_user_characters(session, a.id)
        ensure_user_characters(session, b.id)
        one, two = preset_cards(session, a.id), preset_cards(session, b.id)
        assert set(one) == set(two) == {"reigen", "isla"}
        assert one["isla"].name == two["isla"].name == "艾拉"
        assert one["isla"].mode == "roleplay"
        assert one["reigen"].is_default and not one["isla"].is_default
        for uid in (a.id, b.id):
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(Character)
                    .where(Character.user_id == uid, Character.is_default.is_(True))
                )
                == 1
            )
        assert {row.id for row in one.values()}.isdisjoint(row.id for row in two.values())
        first_book = session.scalar(
            select(CharacterWorldbook.book_id).where(
                CharacterWorldbook.character_id == one["isla"].id
            )
        )
        second_book = session.scalar(
            select(CharacterWorldbook.book_id).where(
                CharacterWorldbook.character_id == two["isla"].id
            )
        )
        assert first_book and second_book and first_book != second_book
        first_entry = session.scalar(
            select(WorldbookEntry).where(WorldbookEntry.book_id == first_book)
        )
        second_entry = session.scalar(
            select(WorldbookEntry).where(WorldbookEntry.book_id == second_book)
        )
        assert first_entry and second_entry
        original = second_entry.content
        first_entry.content = "甲自己的世界书修改"
        one["isla"].personality = "甲自己的角色修改"
        session.flush()
        before_counts = installation_counts(session)
        before_epoch = get_context_epoch(session, a.id)
        ensure_user_characters(session, a.id)
        ensure_user_characters(session, b.id)
        assert installation_counts(session) == before_counts
        assert get_context_epoch(session, a.id) == before_epoch
        assert one["isla"].personality == "甲自己的角色修改"
        assert two["isla"].personality != one["isla"].personality
        assert second_entry.content == original


@pytest.mark.parametrize("referenced", [False, True])
def test_deleted_or_archived_isla_is_never_reseeded(preset_database, referenced):
    _, factory = preset_database
    with factory.begin() as session:
        user, _ = issue_user(session, "来访者")
        ensure_user_characters(session, user.id)
        isla = preset_cards(session, user.id)["isla"]
        isla_id = isla.id
        if referenced:
            session.add(Conversation(user_id=user.id, character_id=isla.id, mode="roleplay"))
            session.flush()
        result = delete_character(session, user.id, isla, isla.revision)
        assert result["status"] == ("archived" if referenced else "deleted")
        session.flush()
        uid = user.id
    # A new login/session must preserve the deletion receipt, not just an identity-map value.
    with factory.begin() as session:
        epoch = get_context_epoch(session, uid)
        ensure_user_characters(session, uid)
        rows = list(
            session.scalars(
                select(Character).where(Character.user_id == uid, Character.preset_key == "isla")
            )
        )
        assert len(rows) == int(referenced)
        if referenced:
            assert rows[0].id == isla_id and rows[0].archived
        assert session.get(CharacterPresetReceipt, (uid, "isla")) is not None
        assert get_context_epoch(session, uid) == epoch


def make_v5_user(engine, factory, *, deleted_reigen=False):
    migrate(engine, "0005_characters_context")
    with factory.begin() as session:
        user, _ = issue_user(session, "升级前用户")
        session.add(ContextVersion(user_id=user.id, epoch=7, characters_initialized=True))
        chosen = Character(user_id=user.id, name="自选默认角色", is_default=True)
        session.add(chosen)
        session.flush()
        chosen_id = chosen.id
        reigen_id = None
        if not deleted_reigen:
            reigen = Character(
                user_id=user.id,
                preset_key="reigen",
                name="编辑后的灵幻",
                personality="保留我修改的设定",
                mode="companion",
                revision=4,
                metadata_json={"user_note": "保留"},
            )
            session.add(reigen)
            session.flush()
            reigen_id = reigen.id
            book = Worldbook(user_id=user.id, name="编辑后的世界书")
            session.add(book)
            session.flush()
            session.add(CharacterWorldbook(character_id=reigen.id, book_id=book.id))
            session.add(
                WorldbookEntry(
                    book_id=book.id, title="我自己的条目", content="不覆盖", constant=True
                )
            )
        conversation = Conversation(user_id=user.id, character_id=chosen.id, title="旧会话")
        memory = Memory(user_id=user.id, character_id=chosen.id, content="保留的手动记忆")
        session.add_all([conversation, memory])
        session.flush()
        return user.id, chosen_id, reigen_id, conversation.id, memory.id


def test_v5_upgrade_adds_isla_and_preserves_edited_reigen_default_and_user_data(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'v5.db'}", initialize=False)
    try:
        uid, chosen_id, reigen_id, cid, mid = make_v5_user(engine, factory)
        assert migrate(engine) == "0006_character_preset_receipts"
        with factory.begin() as session:
            assert session.get(CharacterPresetReceipt, (uid, "reigen")) is not None
            assert session.get(CharacterPresetReceipt, (uid, "isla")) is None
            ensure_user_characters(session, uid)
            roles = preset_cards(session, uid)
            assert set(roles) == {"reigen", "isla"}
            assert roles["reigen"].id == reigen_id
            assert roles["reigen"].name == "编辑后的灵幻"
            assert roles["reigen"].personality == "保留我修改的设定"
            assert roles["reigen"].mode == "companion" and roles["reigen"].revision == 4
            assert roles["reigen"].metadata_json == {"user_note": "保留"}
            assert session.get(Character, chosen_id).is_default
            assert not roles["isla"].is_default and not roles["reigen"].is_default
            assert session.get(Conversation, cid).title == "旧会话"
            assert session.get(Memory, mid).content == "保留的手动记忆"
            assert (
                session.scalar(
                    select(WorldbookEntry.content).where(WorldbookEntry.title == "我自己的条目")
                )
                == "不覆盖"
            )
            assert get_context_epoch(session, uid) == 8
            counts = installation_counts(session)
            ensure_user_characters(session, uid)
            assert installation_counts(session) == counts and get_context_epoch(session, uid) == 8
    finally:
        engine.dispose()


def test_v5_deleted_reigen_gets_a_receipt_and_is_not_resurrected(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'deleted-v5.db'}", initialize=False)
    try:
        uid, chosen_id, _, _, _ = make_v5_user(engine, factory, deleted_reigen=True)
        migrate(engine)
        with factory.begin() as session:
            assert session.get(CharacterPresetReceipt, (uid, "reigen")) is not None
            ensure_user_characters(session, uid)
            assert set(preset_cards(session, uid)) == {"isla"}
            assert session.get(Character, chosen_id).is_default
            assert session.get(User, uid).name == "升级前用户"
    finally:
        engine.dispose()


def test_existing_preset_without_receipt_is_adopted_without_overwriting_or_duplicating(
    preset_database,
):
    _, factory = preset_database
    with factory.begin() as session:
        user, _ = issue_user(session, "来访者")
        ensure_user_characters(session, user.id)
        isla = preset_cards(session, user.id)["isla"]
        isla_id = isla.id
        isla.personality = "已有卡片的编辑"
        session.delete(session.get(CharacterPresetReceipt, (user.id, "isla")))
        session.flush()
        before_epoch = get_context_epoch(session, user.id)
        counts = installation_counts(session)
        ensure_user_characters(session, user.id)
        assert preset_cards(session, user.id)["isla"].id == isla_id
        assert isla.personality == "已有卡片的编辑"
        assert installation_counts(session)[:-1] == counts[:-1]
        assert installation_counts(session)[-1] == counts[-1] + 1
        assert get_context_epoch(session, user.id) == before_epoch


def test_reapplying_v6_adopts_existing_isla_cards_once(preset_database):
    from alembic import command
    from emotional_robot.migrations.manager import config_for

    engine, factory = preset_database
    with factory.begin() as session:
        user, _ = issue_user(session, "来访者")
        ensure_user_characters(session, user.id)
        uid = user.id
        isla_id = preset_cards(session, uid)["isla"].id
    with engine.begin() as connection:
        command.downgrade(config_for(connection), "0005_characters_context")
    migrate(engine)
    with factory.begin() as session:
        assert session.get(CharacterPresetReceipt, (uid, "isla")) is not None
        counts = installation_counts(session)
        epoch = get_context_epoch(session, uid)
        ensure_user_characters(session, uid)
        assert preset_cards(session, uid)["isla"].id == isla_id
        assert installation_counts(session) == counts and get_context_epoch(session, uid) == epoch
