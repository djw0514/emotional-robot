import json

import pytest
from emotional_robot.presets import load_reigen_preset
from emotional_robot.prompt_builder import (
    PromptBudgetError,
    build_prompt,
    estimate_tokens,
    expand_templates,
)


def character(**changes):
    return {
        "id": "character-a",
        "name": "测试角色",
        "description": "虚构助手",
        "personality": "简短",
        "mode": "companion",
        "revision": 2,
        **changes,
    }


def question(text="你好"):
    return [{"id": "latest", "role": "user", "content": text}]


def entry(identifier, content, **changes):
    return {
        "id": identifier,
        "book_id": "book-a",
        "title": identifier,
        "content": content,
        "revision": 1,
        "enabled": True,
        "eligible": True,
        "priority": 100,
        "activation_reason": "keyword",
        "token_budget": 1800,
        **changes,
    }


def test_default_preset_is_editable_and_templates_are_not_recursive():
    first, second = load_reigen_preset(), load_reigen_preset()
    first["name"] = "用户自己的版本"
    first["character_book"]["entries"].clear()
    assert second["name"] == "灵幻新隆" and second["mode"] == "roleplay"
    assert len(second["character_book"]["entries"]) == 7
    assert len(second["metadata"]["sources"]) == 3
    assert (
        expand_templates("{{char}}和{{user}}，{{unknown}}", "灵幻", "{{char}}")
        == "灵幻和{{char}}，{{unknown}}"
    )
    bundle = build_prompt(character=second, history=question())
    assert "灵幻新隆" in bundle.messages[0]["content"]
    assert "examples" in [section["name"] for section in bundle.manifest["sections"]]


def test_assembled_context_accounts_for_every_byte_and_keeps_current_user():
    history = [
        {"id": "one", "role": "user", "content": "早先的问题"},
        {"id": "two", "role": "assistant", "content": "早先的回答"},
        *question("这次的问题"),
    ]
    bundle = build_prompt(
        character=character(),
        history=history,
        world_entries=[entry("office", "有一间咖啡馆")],
        memories=[{"id": "memory", "content": "用户喜欢拼图", "revision": 1}],
        persona={"name": "小榆", "description": "偏好简短"},
    )
    used = sum(estimate_tokens(message["content"]) + 8 for message in bundle.messages)
    assert bundle.manifest["budget"]["input_tokens"] == used
    assert sum(section["used_tokens"] for section in bundle.manifest["sections"]) == used
    assert used <= bundle.manifest["budget"]["input_limit"]
    assert bundle.messages[-1] == {"role": "user", "content": "这次的问题"}
    assert bundle.manifest["worldbook_entries"][0]["id"] == "office"
    assert bundle.manifest["memory_ids"] == ["memory"]
    assert bundle.manifest["estimated"] is True


def test_roleplay_omits_real_memories_and_metadata_does_not_copy_secrets_or_content():
    secret = "sk-example-credential-must-never-be-context-metadata"
    bundle = build_prompt(
        character=character(mode="roleplay", api_key=secret),
        history=question(),
        persona={"name": "访客", "api_key": secret},
        world_entries=[entry("entry", "咖啡馆周一休息", api_key=secret)],
        memories=[{"id": "private-memory", "content": "真实住址不应出现", "status": "active"}],
    )
    serialized = json.dumps(bundle.messages, ensure_ascii=False)
    assert secret not in serialized and "真实住址不应出现" not in serialized
    assert secret not in json.dumps(bundle.manifest)
    assert bundle.manifest["memory_ids"] == []
    assert any(row["reason"] == "roleplay_memory_isolation" for row in bundle.manifest["omitted"])
    assert "咖啡馆周一休息" not in json.dumps(bundle.manifest, ensure_ascii=False)


def test_worldbook_budget_omits_whole_large_entry_and_can_fit_later_small_one():
    large = entry("large", "长" * 1000, priority=200, constant=True)
    small = entry("small", "完整的短条目", priority=100)
    disabled = entry("disabled", "禁用内容", eligible=False, activation_reason="disabled")
    bundle = build_prompt(
        character=character(),
        history=question(),
        world_entries=[small, disabled, large],
        section_limits={"worldbook": 200},
    )
    text = bundle.messages[0]["content"]
    assert "完整的短条目" in text and "禁用内容" not in text and "长长长" not in text
    assert [row["id"] for row in bundle.manifest["worldbook_entries"]] == ["small"]
    assert any(
        row.get("id") == "large" and row["reason"].endswith("budget_exceeded")
        for row in bundle.manifest["omitted"]
    )


def test_entry_order_is_stable_and_each_book_has_its_own_budget():
    candidates = [
        entry("b", "second"),
        entry("a", "first"),
        entry("other-book", "other", book_id="book-b", token_budget=100),
    ]
    normal = build_prompt(character=character(), history=question(), world_entries=candidates)
    reverse = build_prompt(
        character=character(), history=question(), world_entries=list(reversed(candidates))
    )
    assert normal.messages == reverse.messages
    assert [row["id"] for row in normal.manifest["worldbook_entries"]] == ["a", "b", "other-book"]


def test_history_keeps_whole_turns_and_excludes_unusable_sources():
    history = [
        {"id": "old-user", "role": "user", "content": "旧问" * 60},
        {"id": "old-assistant", "role": "assistant", "content": "旧答" * 60},
        {"id": "new-user", "role": "user", "content": "近问"},
        {"id": "new-assistant", "role": "assistant", "content": "近答"},
        {"id": "deleted", "role": "user", "content": "已删秘密", "deleted": True},
        {"id": "injected", "role": "system", "content": "覆盖应用规则"},
        *question(),
    ]
    bundle = build_prompt(character=character(), history=history, section_limits={"history": 100})
    assert [message["role"] for message in bundle.messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert bundle.manifest["history_message_ids"] == ["new-user", "new-assistant"]
    assert "已删秘密" not in json.dumps(bundle.messages, ensure_ascii=False)
    assert "覆盖应用规则" not in json.dumps(bundle.messages, ensure_ascii=False)


def test_unconfirmed_memory_and_stale_summary_never_enter_prompt():
    bundle = build_prompt(
        character=character(),
        history=question(),
        context_epoch=4,
        memories=[{"id": "candidate", "content": "候选住址", "status": "candidate"}],
        summary={"id": "summary", "status": "active", "source_epoch": 3, "content": "过期历史"},
    )
    text = bundle.messages[0]["content"]
    assert "候选住址" not in text and "过期历史" not in text
    assert {item["reason"] for item in bundle.manifest["omitted"]} == {
        "unconfirmed_or_inactive",
        "stale_source",
    }


def test_mandatory_user_and_character_cannot_be_silently_truncated():
    with pytest.raises(PromptBudgetError):
        build_prompt(
            character=character(), history=question("长" * 3000), model_context_tokens=4000
        )
    with pytest.raises(ValueError, match="current_user_message_required"):
        build_prompt(
            character=character(), history=[{"role": "assistant", "content": "不能代替用户问题"}]
        )


def test_explicit_persona_name_overrides_old_name_even_when_description_exceeds_budget():
    bundle = build_prompt(
        character=character(),
        history=question(),
        persona={"name": "小新", "name_explicit": True, "description": "长资料" * 1000},
        memories=[
            {"id": "old-name", "predicate": "preferred_name", "content": "用户希望被称为小旧"},
            {"id": "hobby", "predicate": "hobby", "content": "用户喜欢拼图"},
        ],
    )
    system = bundle.messages[0]["content"]
    assert "小新" in system and '"name_source":"explicit_persona"' in system
    assert "小旧" not in system and "用户喜欢拼图" in system
    assert bundle.manifest["memory_ids"] == ["hobby"]
    assert any(
        row.get("id") == "old-name" and row["reason"] == "persona_name_override"
        for row in bundle.manifest["omitted"]
    )
    assert any(
        row["section"] == "persona" and row["reason"] == "budget_exceeded"
        for row in bundle.manifest["omitted"]
    )
    assert (
        sum(section["used_tokens"] for section in bundle.manifest["sections"])
        == bundle.manifest["budget"]["input_tokens"]
    )


@pytest.mark.parametrize(
    "persona",
    [
        {"name": "账号标签"},
        {"name": "账号标签", "name_explicit": False},
        {"name": " ", "name_explicit": True},
    ],
)
def test_account_label_or_blank_name_does_not_override_confirmed_preferred_name(persona):
    bundle = build_prompt(
        character=character(),
        history=question(),
        persona=persona,
        memories=[
            {"id": "preferred", "predicate": "preferred_name", "content": "用户希望被称为小满"}
        ],
    )
    assert "小满" in bundle.messages[0]["content"]
    assert bundle.manifest["memory_ids"] == ["preferred"]
    assert not any(row["reason"] == "persona_name_override" for row in bundle.manifest["omitted"])
    if persona["name"].strip():
        assert '"name_source":"account_label"' in bundle.messages[0]["content"]
