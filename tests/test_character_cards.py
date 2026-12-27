import json
from pathlib import Path

import httpx
import pytest
from conftest import conversation, send
from emotional_robot.app import create_app
from emotional_robot.characters import CHARACTER_FIELDS
from emotional_robot.config import Settings
from emotional_robot.presets import PRESET_LOADERS, load_shiroha_preset
from emotional_robot.providers import CompatibleProvider
from fastapi.testclient import TestClient
from sqlalchemy import event

CARDS = Path(__file__).resolve().parents[1] / "assets" / "characters"


def read_book(client, headers, card):
    (book_id,) = card["worldbook_ids"]
    response = client.get(f"/v1/worldbooks/{book_id}", headers=headers)
    assert response.status_code == 200
    book = response.json()
    # Entry IDs are allocated independently for every card and every user.
    return {
        "name": book["name"],
        "scan_depth": book["scan_depth"],
        "token_budget": book["token_budget"],
        "enabled": book["enabled"],
        "entries": sorted(
            (e["title"], e["keywords"], e["content"], e["constant"], e["enabled"], e["priority"])
            for e in book["entries"]
        ),
    }


@pytest.mark.parametrize("key", PRESET_LOADERS)
def test_portable_v2_card_matches_the_installed_preset(system, key):
    _, client, headers, _ = system
    preset = PRESET_LOADERS[key]()
    portable = json.loads((CARDS / f"{key}.v2.json").read_text(encoding="utf-8"))
    notes = portable["data"]["creator_notes"]
    assert all(source["url"] in notes for source in preset["metadata"]["sources"])
    cards = client.get("/v1/characters", headers=headers).json()
    original = next(row for row in cards if row["name"] == preset["name"])
    response = client.post("/v1/characters/import", headers=headers, json={"card": portable})
    assert response.status_code == 201, response.text
    assert response.json()["warnings"] == []
    copy = response.json()["character"]
    assert copy["id"] != original["id"] and not copy["is_default"]
    assert copy["worldbook_ids"] != original["worldbook_ids"]
    for field in CHARACTER_FIELDS:
        assert copy[field] == original[field] == preset[field]
    book = read_book(client, headers, original)
    assert book == read_book(client, headers, copy)
    exported = client.get(f"/v1/characters/{original['id']}/export", headers=headers).json()
    assert exported["data"]["character_book"]["name"] == book["name"]
    assert client.get("/v1/characters", headers=headers).json()[0]["name"] == "灵幻新隆"


def test_long_character_name_and_multiple_books_still_round_trip(system):
    _, client, a, _ = system
    card = {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {"name": "羽" * 100, "character_book": {"entries": []}},
    }
    imported = client.post("/v1/characters/import", headers=a, json={"card": card})
    assert imported.status_code == 201
    role = imported.json()["character"]
    second = client.post("/v1/worldbooks", headers=a, json={"name": "第二本"}).json()
    ids = [second["id"], *role["worldbook_ids"]]
    path = f"/v1/characters/{role['id']}"
    result = client.put(
        f"{path}/worldbooks", headers=a, json={"revision": role["revision"], "worldbook_ids": ids}
    )
    assert result.status_code == 200
    listed = client.get("/v1/characters", headers=a).json()
    assert next(row for row in listed if row["id"] == role["id"])["worldbook_ids"] == sorted(ids)
    merged = client.get(f"{path}/export", headers=a).json()
    assert len(merged["data"]["character_book"]["name"]) <= 100
    assert client.post("/v1/characters/import", headers=a, json={"card": merged}).status_code == 201


def test_shiroha_conversation_uses_her_greeting_examples_and_matching_island_lore(system):
    app, _, a, b = system
    sent = []

    def capture(request):
        sent.append(json.loads(request.content)["messages"])
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"好啊。"}}]}\n\ndata: [DONE]\n\n'
        )

    provider = CompatibleProvider(
        Settings(_env_file=None, model_api_key="mock-key"), transport=httpx.MockTransport(capture)
    )
    settings = app.state.settings.model_copy(update={"provider": "compatible"})
    with TestClient(create_app(settings, provider=provider)) as client:
        cards = client.get("/v1/characters", headers=a).json()
        (card,) = [row for row in cards if row["name"] == "鸣濑白羽"]
        assert card["mode"] == "roleplay" and not card["is_default"]
        book_id = card["worldbook_ids"][0]
        assert client.get(f"/v1/worldbooks/{book_id}", headers=b).status_code == 404
        cid = conversation(client, a, card["id"])
        path = f"/v1/conversations/{cid}"
        (greeting,) = client.get(f"{path}/messages", headers=a).json()
        assert greeting["origin"] == "character_greeting"
        assert greeting["content"] == load_shiroha_preset()["first_mes"]
        assert "event: completed" in send(client, a, cid, "スイカバー是什么？").text
        manifest = client.get(f"{path}/context", headers=a).json()
        assert manifest["mode"] == "roleplay" and not manifest["memory_ids"]
        assert {(e["title"], e["reason"]) for e in manifest["worldbook_entries"]} == {
            ("西瓜冰棒", "keyword"),
            ("相识从这次聊天开始", "constant"),
        }
        assert all(e["book_id"] == book_id for e in manifest["worldbook_entries"])
        prompt = sent[0][0]["content"]
        assert "鸣濑白羽" in prompt and "鸟白岛" in prompt and "スイカバー" in prompt
        assert "灵幻新隆" not in prompt and "艾拉" not in prompt and "{{" not in prompt
        assert sent[0][1] == {"role": "assistant", "content": greeting["content"]}
        assert {"examples", "role_scenario"} <= {s["name"] for s in manifest["sections"]}
        question = "暑假去鳥白島的海边，你外公和 Hairi 会来吗？"
        assert "event: completed" in send(client, a, cid, question, "next").text
        details = client.get(f"{path}/context", headers=a).json()
        assert len(details["worldbook_entries"]) == 7
        assert details["budget"]["input_tokens"] <= details["budget"]["input_limit"]
        assert "event: completed" in send(client, a, cid, "ALKA身世，七海，白羽线结局", "late").text
        for entry in load_shiroha_preset()["character_book"]["entries"]:
            if not entry["enabled"]:
                assert entry["content"] not in sent[-1][0]["content"]


def test_shiroha_aliases_and_story_spoilers_are_separate(system):
    _, client, headers, _ = system
    cards = client.get("/v1/characters", headers=headers).json()
    card = next(row for row in cards if row["name"] == "鸣濑白羽")
    (book_id,) = card["worldbook_ids"]
    path = f"/v1/worldbooks/{book_id}"
    entries = client.get(path, headers=headers).json()["entries"]
    assert len(entries) == 68
    assert sum(e["enabled"] for e in entries) == 46
    optional = [
        e
        for e in entries
        if e["title"].startswith(
            ("白羽线 · ", "苍线 · ", "ALKA · ", "Pocket · ", "RB尾声 · ", "SS · ")
        )
    ]
    assert len(optional) == 22 and all(not e["enabled"] for e in optional)
    assert [e["title"] for e in entries if e["constant"]] == ["相识从这次聊天开始"]

    def active(question):
        cid = conversation(client, headers, card["id"])
        assert "event: completed" in send(client, headers, cid, question).text
        manifest = client.get(f"/v1/conversations/{cid}/context", headers=headers).json()
        return {e["title"] for e in manifest["worldbook_entries"]}

    assert active("字" * 1500) == {"相识从这次聊天开始"}
    assert active("电话接通了。明天有空？") == {"相识从这次聊天开始", "她主动拨出的电话"}
    assert active("漫画上的灵弹，拿来跟河神打招呼？") == {
        "相识从这次聊天开始",
        "蓄水池边",
        "给小动作起个大名字",
    }
    assert active("冰柜刚补货了，蜜瓜味的也行吗？") == {
        "相识从这次聊天开始",
        "西瓜冰棒",
        "等冰柜补货",
    }
    assert active("海萤、蝶番契约、折纸船、RB尾声、神田的事") == {"相识从这次聊天开始"}
    for alias in ("海己", "海未", "小海", "加藤うみ"):
        assert active(f"{alias}来了吗？") == {"相识从这次聊天开始", "加藤家的小海"}
    question = "在蓄水池聊七影蝶、白羽线的预知、ALKA身世、七海和再访鸟白岛。"
    daily = {"相识从这次聊天开始", "蓄水池边", "入夜后发光的蝶", "鸟白岛与渡轮"}
    assert active(question) == daily
    target = next(e for e in optional if e["title"] == "白羽线 · 水里的片段")
    updated = client.patch(
        f"{path}/entries/{target['id']}",
        headers=headers,
        json={"revision": target["revision"], "enabled": True},
    )
    assert updated.status_code == 200
    assert active(question) == daily | {target["title"]}
    assert active("秘密基地的乒乓球？") == {"相识从这次聊天开始", "秘密基地的球台"}


def test_character_listing_queries_do_not_grow_with_the_number_of_cards(system):
    app, client, a, _ = system
    with app.state.factory() as session:
        engine = session.get_bind()

    def measure():
        statements = []

        def record(conn, cursor, statement, parameters, context, many):
            statements.append(statement.strip().split()[0].upper())

        event.listen(engine, "before_cursor_execute", record)
        try:
            response = client.get("/v1/characters", headers=a)
            assert response.status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert set(statements) == {"SELECT"}
        return len(statements), response.json()

    # Warm up once to separate initial installation from ordinary list reads.
    initial = client.get("/v1/characters", headers=a).json()
    before, rows = measure()
    assert rows == initial
    for i in range(4):
        assert (
            client.post("/v1/characters", headers=a, json={"name": f"测试角色{i}"}).status_code
            == 201
        )
    after, larger = measure()
    assert len(larger) == len(rows) + 4
    assert after == before
    for item in larger:
        assert item == client.get(f"/v1/characters/{item['id']}", headers=a).json()
