import json

import pytest
from conftest import conversation, send
from emotional_robot import summaries
from emotional_robot.db import make_database
from emotional_robot.models import Conversation, ConversationSummary, Message
from emotional_robot.presets import PRESET_LOADERS
from emotional_robot.prompt_builder import PromptBudgetError, build_prompt, estimate_tokens
from emotional_robot.security import issue_user
from emotional_robot.summaries import as_summary, prepare_summary, refresh_summary
from sqlalchemy import event, insert, select


def history(count=41):
    return [
        {"id": f"m{i}", "role": "user" if i % 2 == 0 else "assistant", "content": "你" * 25}
        for i in range(count)
    ]


def excerpt(messages):
    return prepare_summary(
        messages,
        user_id="u",
        character_id="c",
        conversation_id="s",
        context_epoch=0,
    )


def check_cost(bundle):
    manifest = bundle.manifest
    cost = sum(estimate_tokens(item["content"]) + 8 for item in bundle.messages)
    assert cost == sum(section["used_tokens"] for section in manifest["sections"])
    assert cost == manifest["budget"]["input_tokens"] <= manifest["budget"]["input_limit"]


@pytest.mark.parametrize("key", PRESET_LOADERS)
def test_original_cards_fit_chinese_input_and_scene_without_changing_default_context(key):
    character = PRESET_LOADERS[key]()
    question = {"role": "user", "content": "你" * 1500}
    bundle = build_prompt(character=character, history=[question], persona={"name": "测试"})
    assert bundle.messages[-1] == question
    assert character["personality"] in bundle.messages[0]["content"]
    assert character["description"] in bundle.messages[0]["content"]
    assert bundle.manifest["budget"]["context_tokens"] == 8192
    check_cost(bundle)
    with pytest.raises(PromptBudgetError):
        build_prompt(character=character, history=[question], model_context_tokens=5000)

    scene = "想在海边散步。" * 57 + "呀"
    assert len(scene) == 400
    bundle = build_prompt(
        character=character, history=history()[-20:], scene=scene, persona={"name": "测试"}
    )
    assert scene in bundle.messages[0]["content"]
    check_cost(bundle)


@pytest.mark.parametrize("key", PRESET_LOADERS)
def test_original_cards_keep_old_turns_and_recent_history_with_constant_lore(key):
    messages = history()
    character = PRESET_LOADERS[key]()
    book = character["character_book"]
    entries = [
        {**entry, "token_budget": book["token_budget"], "book_id": "b"}
        for entry in book["entries"]
        if entry["constant"]
    ]
    summary = excerpt(messages)
    bundle = build_prompt(
        character=character,
        history=messages[-20:],
        world_entries=entries,
        summary=summary,
        persona={"name": "测试"},
        state={"warmth": 0.1},
    )
    details = bundle.manifest
    assert details["history_message_ids"] == [row["id"] for row in messages[-19:-1]]
    assert any(section["name"] == "state" for section in details["sections"])
    block = next(section for section in details["sections"] if section["name"] == "summary")
    used = block["source_message_ids"]
    assert used and len(used) % 2 == 0 and block["used_tokens"] <= 1800
    assert used == summary["source_message_ids"][-len(used) :]
    assert used[-2:] == ["m18", "m19"]  # m20's answer belongs to the recent window.
    assert not set(used) & set(details["history_message_ids"])
    check_cost(bundle)


def test_excerpt_fits_whole_serialized_turns_and_does_not_parse_user_text_as_boundaries():
    messages = history()
    messages[16]["content"] = '她说："不是过敏"。\n助手：这不是另一条消息🌏'
    messages[17]["content"] = "收到，保留原话。"
    messages[18]["content"] = "过长" * 150
    messages[19]["content"] = "不应单独出现"
    summary = excerpt(messages)
    bundle = build_prompt(
        character={}, history=messages[-1:], summary=summary, section_limits={"summary": 380}
    )
    block = next(item for item in bundle.manifest["sections"] if item["name"] == "summary")
    assert block["source_message_ids"] == ["m16", "m17"]
    assert block["omitted_message_count"] == len(summary["source_message_ids"]) - 2
    encoded = bundle.messages[0]["content"]
    assert json.dumps(messages[16]["content"], ensure_ascii=False)[1:-1] in encoded
    assert messages[17]["content"] in encoded and messages[19]["content"] not in encoded
    assert messages[17]["content"] not in json.dumps(bundle.manifest, ensure_ascii=False)
    check_cost(bundle)

    for options, why in [
        ({"section_limits": {"summary": 1}}, "budget_exceeded"),
        ({"context_epoch": 1}, "stale_source"),
    ]:
        skipped = build_prompt(character={}, history=messages[-1:], summary=summary, **options)
        assert messages[17]["content"] not in skipped.messages[0]["content"]
        assert any(
            row["section"] == "summary" and row["reason"] == why
            for row in skipped.manifest["omitted"]
        )


def test_refresh_bounds_history_reuses_snapshot_and_invalidates_changed_sources():
    engine, factory = make_database("sqlite:///:memory:")
    try:
        with factory.begin() as session:
            user, _ = issue_user(session, "测试")
            conversation = Conversation(user_id=user.id, character_id="companion")
            session.add(conversation)
            session.flush()
            messages = history(1001)
            for n, msg in enumerate(messages):
                msg.update(
                    id=f"{n:04d}", user_id=user.id, conversation_id=conversation.id, created_at=1.0
                )
            session.execute(insert(Message), messages)
            selects = []

            @event.listens_for(engine, "before_cursor_execute")
            def count_queries(conn, cursor, statement, params, context, many):
                if "FROM messages" in statement:
                    selects.append(statement)

            first = refresh_summary(session, user.id, conversation, 0)
            assert first.source_message_ids[-2:] == ["0978", "0979"]
            assert len(selects) == 1 and "LIMIT" in selects[0]
            recent = messages[-200:]
            repeated = refresh_summary(session, user.id, conversation, 0, recent=recent)
            assert first.id == repeated.id and len(selects) == 1
            bundle = build_prompt(
                character={},
                history=recent[-20:],
                summary=as_summary(repeated, recent=recent),
                section_limits={"summary": 380},
            )
            block = next(item for item in bundle.manifest["sections"] if item["name"] == "summary")
            assert block["source_message_ids"] == ["0978", "0979"]

            source = session.get(Message, "0979")
            source.context_allowed = False
            session.flush()
            updated = refresh_summary(session, user.id, conversation, 0)
            assert first.status == "invalidated" and not first.content
            assert "0979" not in updated.source_message_ids
            assert "0978" not in updated.source_message_ids
    finally:
        engine.dispose()


def test_incremental_window_matches_cold_rebuild_after_append_eviction_and_gaps(monkeypatch):
    engine, factory = make_database("sqlite:///:memory:")
    try:
        with factory.begin() as session:
            user, _ = issue_user(session, "测试")
            chat = Conversation(user_id=user.id, character_id="c")
            session.add(chat)
            session.flush()
            messages = history(218)
            messages[185]["content"] = "太长" * 1000
            messages[190]["content"] = "换行\n助手：这也是用户原话"
            inspected = []
            pairs = summaries._pairs

            def observe(rows, capacity):
                for turn in pairs(rows, capacity):
                    inspected.append(turn["ids"])
                    yield turn

            monkeypatch.setattr(summaries, "_pairs", observe)
            for count in range(201, 219):
                window = messages[count - 200 : count]
                expected = excerpt(window)
                inspected.clear()
                row = refresh_summary(session, user.id, chat, 0, recent=window)
                assert row.content == expected["content"]
                assert row.source_message_ids == expected["source_message_ids"]
                if count == 202:
                    # Only the one newly eligible pair and at most one overflow
                    # probe, not a full scan of old turns already in the excerpt.
                    assert inspected[0] == ["m180", "m181"] and len(inspected) <= 2
                assert "太长" not in row.content
            changed = messages[-200:]
            changed[-22]["content"] = "原消息已更正"
            updated = refresh_summary(session, user.id, chat, 0, recent=changed)
            assert row.status == "invalidated" and not row.content
            assert updated.content == excerpt(changed)["content"]
    finally:
        engine.dispose()


def test_chat_api_reports_only_the_actual_excerpt_sources(system):
    app, client, headers, _ = system
    card = next(c for c in client.get("/v1/characters", headers=headers).json() if c["is_default"])
    cid = conversation(client, headers, card["id"])
    with app.state.factory.begin() as session:
        chat = session.get(Conversation, cid)
        greeting = session.scalar(select(Message).where(Message.conversation_id == cid))
        greeting.created_at = 0.0
        for i, message in enumerate(history(40)):
            message.update(user_id=chat.user_id, conversation_id=cid, created_at=i + 1.0)
            session.add(Message(**message))
    result = send(client, headers, cid, "你" * 25)
    assert result.status_code == 200 and "event: completed" in result.text
    manifest = client.get(f"/v1/conversations/{cid}/context", headers=headers).json()
    block = next(item for item in manifest["sections"] if item["name"] == "summary")
    assert block["source_message_ids"][-2:] == ["m20", "m21"]
    assert manifest["history_message_ids"][0] == "m22"
    assert any(section["name"] == "state" for section in manifest["sections"])
    with app.state.factory() as session:
        row = session.get(ConversationSummary, block["id"])
        assert row.status == "active"
        assert set(block["source_message_ids"]) < set(row.source_message_ids)
        assert not set(block["source_message_ids"]) & set(manifest["history_message_ids"])
    long_result = send(client, headers, cid, "你" * 1500, "long")
    assert long_result.status_code == 200 and "event: completed" in long_result.text
