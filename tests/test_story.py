"""Roleplay continuity must never enter the real-memory pipeline."""

import json
import time

import pytest
from conftest import conversation, send
from emotional_robot.app import create_app
from emotional_robot.backup import backup_sqlite, restore_sqlite
from emotional_robot.ledger import replay_deletions
from emotional_robot.models import ChatRun, Message, StoryNote, StoryTurn, Task
from emotional_robot.prompt_builder import build_prompt
from emotional_robot.providers import CompatibleProvider, DemoProvider, ProviderError
from fastapi.testclient import TestClient
from sqlalchemy import select


def cards(client, h):
    return {
        c["name"]: c["id"]
        for c in client.get("/v1/characters", headers=h).json()
        if c["mode"] == "roleplay"
    }


def enabled(client, h, name="鸣濑白羽"):
    char = cards(client, h)[name]
    cid = conversation(client, h, char)
    root = f"/v1/characters/{char}/story"
    view = client.get(root, headers=h).json()
    assert not view["enabled"] and view["revision"] == 0
    r = client.patch(root, headers=h, json={"enabled": True, "revision": 0})
    assert r.is_success and r.json()["enabled"]
    return char, cid, root


def save(client, h, cid, root, text="约定周末去灯塔", key="source"):
    first = send(client, h, cid, text, client_id=key)
    assert "event: completed" in first.text
    params = {"conversation_id": cid}
    view = client.get(root, headers=h, params=params).json()
    source = next(m for m in view["sources"] if m["content"] == text)
    r = client.post(
        root + "/notes",
        headers=h,
        params=params,
        json={
            "revision": view["revision"],
            "source_message_id": source["id"],
            "content": text,
            "ttl_days": 7,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


class Capturing(CompatibleProvider):
    def __init__(self):
        self.prompts = []

    async def stream_messages(self, messages, **kwargs):
        self.prompts.append(messages)
        yield "记住这段旅程。"


@pytest.mark.parametrize("name", ["鸣濑白羽", "灵幻新隆", "艾拉"])
def test_agreement_is_opt_in_scoped_and_reaches_only_roleplay(system, name):
    base, _, a, b = system
    observer = Capturing()
    app = create_app(base.state.settings, provider=observer)
    with TestClient(app) as client:
        char, cid, root = enabled(client, a, name)
        saved = save(client, a, cid, root)
        note = saved["notes"][0]
        assert saved["turn_count"] == 1 and note["expires_at"] > time.time()
        assert client.get(root, headers=b).status_code == 404
        assert client.get(root, headers=b, params={"conversation_id": cid}).status_code == 404
        new_chat = conversation(client, a, char)
        result = send(client, a, new_chat, "我们周末去哪儿？")
        assert "event: completed" in result.text
        assert note["content"] in observer.prompts[-1][0]["content"]
        manifest = client.get(f"/v1/conversations/{new_chat}/context", headers=a).json()
        used = next(s for s in manifest["sections"] if s["name"] == "story")
        assert used["id"] == note["id"] and used["source_message_id"] == note["source_message_id"]
        assert note["content"] not in json.dumps(manifest, ensure_ascii=False)
        assert manifest["memory_ids"] == []
        assert '"replayed": true' in send(client, a, new_chat, "我们周末去哪儿？").text
        assert len(observer.prompts) == 2
        other_char = next(value for value in cards(client, a).values() if value != char)
        same_card_real = client.post(
            "/v1/conversations", headers=a, json={"character_id": char, "mode": "companion"}
        ).json()["id"]
        others = [
            (a, conversation(client, a, other_char)),
            (b, conversation(client, b, cards(client, b)[name])),
            (a, same_card_real),
        ]
        for h, other in others:
            assert "event: completed" in send(client, h, other, "周末呢？", remember=False).text
            assert note["content"] not in str(observer.prompts[-1])
            assert "【relationship" not in str(observer.prompts[-1])
            assert client.get(root, headers=a, params={"conversation_id": other}).status_code == 404
        current = client.get(root, headers=a).json()
        assert current["turn_count"] == 2
        client.delete(
            root + "/notes/" + note["id"], headers=a, params={"revision": current["revision"]}
        ).raise_for_status()
        empty = conversation(client, a, char)
        assert "event: completed" in send(client, a, empty, "我们约好去哪儿来着？").text
        prompt = observer.prompts[-1][0]["content"]
        assert "无据时说无法确认" in prompt
        assert "不推断亲密或共同经历" in prompt
        assert "【story" not in prompt and note["content"] not in str(observer.prompts[-1])
        with app.state.factory() as db:
            assert db.scalar(select(Task.id)) is None


def test_story_budget_keeps_whole_notes_and_never_overrides_real_mode():
    latest = {"id": "latest", "revision": 1, "source_message_id": "m1", "content": "北岸" * 130}
    older = {"id": "older", "revision": 2, "source_message_id": "m2", "content": "南岛" * 130}
    story = {"stage": "熟悉", "notes": [latest, older]}
    history = [{"id": "now", "role": "user", "content": "见面地点？"}]
    rp = build_prompt(character={"mode": "roleplay"}, history=history, story=story)
    assert latest["content"] in rp.messages[0]["content"]
    assert "南岛" not in rp.messages[0]["content"]
    omission = next(item for item in rp.manifest["omitted"] if item["section"] == "story")
    assert omission["id"] == "older" and omission["reason"] == "budget_exceeded"
    assert "南岛" not in str(rp.manifest) and "北岸" not in str(rp.manifest)
    real = build_prompt(character={"mode": "companion"}, history=history, story=story)
    assert "北岸" not in str(real.messages) and "南岛" not in str(real.messages)
    assert not any(s["name"] in {"story", "relationship"} for s in real.manifest["sections"])


@pytest.mark.parametrize("name", ["鸣濑白羽", "灵幻新隆", "艾拉"])
def test_revision_source_and_expiry_guards(system, name):
    app, client, h, _ = system
    char, cid, root = enabled(client, h, name)
    saved = save(client, h, cid, root)
    note = saved["notes"][0]
    data = {
        "revision": saved["revision"],
        "content": "改约灯塔",
        "source_message_id": note["source_message_id"],
    }
    assert client.post(root + "/notes", headers=h, json=data).status_code == 409
    other = conversation(client, h, next(x for x in cards(client, h).values() if x != char))
    send(client, h, other, "别处的约定")
    foreign = next(
        m["id"]
        for m in client.get(f"/v1/conversations/{other}/messages", headers=h).json()
        if m["role"] == "user"
    )
    assert (
        client.post(
            root + "/notes", headers=h, json={**data, "source_message_id": foreign}
        ).status_code
        == 404
    )
    assert client.post(root + "/notes", headers=h, json={**data, "ttl_days": -1}).status_code == 422
    assert client.patch(root, headers=h, json={"revision": 0, "enabled": False}).status_code == 409
    path = root + "/notes/" + note["id"]
    unchanged = client.patch(
        path,
        headers=h,
        params={"conversation_id": cid},
        json={"revision": saved["revision"], "content": note["content"]},
    )
    assert unchanged.json() == saved
    with app.state.factory() as db:
        assert db.get(Message, note["source_message_id"]).context_allowed
    edit = client.patch(
        path, headers=h, json={"revision": saved["revision"], "content": "改到周三"}
    ).json()
    assert edit["notes"][0]["revision"] == 2
    assert edit["notes"][0]["expires_at"] == note["expires_at"]
    assert client.delete(path, headers=h, params={"revision": saved["revision"]}).status_code == 409
    assert send(client, h, cid, note["content"], "source").status_code == 409
    send(client, h, cid, "下一次呢？", "next")
    manifest = client.get(f"/v1/conversations/{cid}/context", headers=h).json()
    assert note["source_message_id"] not in manifest["history_message_ids"]
    assert any(s["name"] == "story" and s["revision"] == 2 for s in manifest["sections"])
    with app.state.factory.begin() as db:
        db.get(StoryNote, note["id"]).expires_at = time.time() - 10
    send(client, h, cid, "到期检查", "expiry")
    manifest = client.get(f"/v1/conversations/{cid}/context", headers=h).json()
    assert not any(s["name"] == "story" for s in manifest["sections"])
    assert client.get(root, headers=h).json()["notes"][0]["expired"]


def test_paused_expiry_and_relationship_progress_are_independent(system):
    app, client, h, _ = system
    _, cid, root = enabled(client, h)
    saved = save(client, h, cid, root)
    for i in range(4):
        assert "event: completed" in send(client, h, cid, "问好", str(i)).text
    view = client.get(root, headers=h).json()
    assert (view["stage"], view["turn_count"]) == ("熟悉", 5)
    reset = client.post(
        root + "/reset", headers=h, json={"revision": view["revision"], "target": "relationship"}
    ).json()
    assert reset["turn_count"] == 0 and reset["notes"] == saved["notes"]
    client.patch(
        root, headers=h, json={"revision": reset["revision"], "enabled": False}
    ).raise_for_status()
    note = saved["notes"][0]
    with app.state.factory.begin() as db:
        db.get(StoryNote, note["id"]).expires_at = time.time() - 10
    send(client, h, cid, "过期后", "paused")
    manifest = client.get(f"/v1/conversations/{cid}/context", headers=h).json()
    assert note["source_message_id"] not in manifest["history_message_ids"]
    assert not any(s["name"] in ("story", "relationship") for s in manifest["sections"])
    view = client.get(root, headers=h).json()
    assert view["turn_count"] == 0 and view["notes"][0]["expired"]


@pytest.mark.parametrize(
    "action", ["note", "all", "edit", "message", "conversation", "all_chats", "early_snapshot"]
)
def test_forgetting_survives_restore_without_replaying_old_notes(system, tmp_path, action):
    app, client, h, _ = system
    _, cid, root = enabled(client, h)
    backup = tmp_path / "prior.db"
    output = tmp_path / "restored.db"
    text = "不能从旧快照恢复的秘密约定"
    if action == "early_snapshot":
        send(client, h, cid, text, "source")
        backup_sqlite(app.state.settings, backup)
    saved = save(client, h, cid, root, text)
    note = saved["notes"][0]
    source = note["source_message_id"]
    if action != "early_snapshot":
        backup_sqlite(app.state.settings, backup)
    path = root + "/notes/" + note["id"]
    if action == "note":
        r = client.delete(path, headers=h, params={"revision": saved["revision"]})
    elif action == "edit":
        r = client.patch(path, headers=h, json={"revision": saved["revision"], "content": "新约定"})
    elif action in ("all", "early_snapshot"):
        r = client.post(
            root + "/reset", headers=h, json={"revision": saved["revision"], "target": "all"}
        )
    else:
        target = {
            "message": f"/v1/conversations/{cid}/messages/{source}",
            "conversation": f"/v1/conversations/{cid}",
            "all_chats": "/v1/conversations",
        }
        r = client.delete(target[action], headers=h)
    assert r.is_success
    assert text not in json.dumps(app.state.ledger.events(), ensure_ascii=False)
    assert text not in client.get(root, headers=h).text
    result = restore_sqlite(app.state.settings, backup, output)
    assert result["replayed_deletions"] == 1
    restored = create_app(
        app.state.settings.model_copy(update={"database_url": f"sqlite:///{output}"})
    )
    with TestClient(restored) as second:
        assert replay_deletions(restored.state.factory, restored.state.ledger) == 0
        view = second.get(root, headers=h).json()
        assert view["notes"] == []
        if action not in ("edit", "note"):
            assert view["turn_count"] == 0
        with restored.state.factory() as db:
            assert not db.get(Message, source).context_allowed
        assert send(second, h, cid, text, "source").status_code in (404, 409)


def test_a_failed_attempt_cannot_reintroduce_a_revoked_agreement(system):
    base, client, h, _ = system
    _, cid, root = enabled(client, h)
    text = "在废弃车站等一班夜车"

    class Offline(DemoProvider):
        async def stream(self, history, memories):
            raise ProviderError("offline")
            yield ""

    with TestClient(create_app(base.state.settings, provider=Offline())) as offline:
        assert "event: error" in send(offline, h, cid, text, "failed").text
    observer = Capturing()
    with TestClient(create_app(base.state.settings, provider=observer)) as proxy:
        saved = save(proxy, h, cid, root, text)
        assert saved["turn_count"] == 1
        assert sum(msg["content"] == text for msg in observer.prompts[-1]) == 1
        proxy.delete(
            root + "/notes/" + saved["notes"][0]["id"],
            headers=h,
            params={"revision": saved["revision"]},
        ).raise_for_status()
        assert "event: completed" in send(proxy, h, cid, "我们有约定吗？", "after").text
        assert text not in str(observer.prompts[-1])
        rows = proxy.get(f"/v1/conversations/{cid}/messages", headers=h).json()
        assert sum(row["content"] == text for row in rows) == 2


def test_failed_and_revoked_runs_do_not_advance_relationship(system):
    base, client, h, _ = system
    _, cid, root = enabled(client, h)
    saved = save(client, h, cid, root)

    class Revoked(DemoProvider):
        async def stream(self, history, memories):
            if history[-1]["content"] == "模拟错误":
                raise ProviderError("offline")
            client.post(
                root + "/reset", headers=h, json={"revision": saved["revision"], "target": "all"}
            ).raise_for_status()
            yield "过时回复"

    other = create_app(base.state.settings, provider=Revoked())
    with TestClient(other) as proxy:
        for key in ["模拟错误", "撤销"]:
            result = send(proxy, h, cid, key, key)
            assert "event: error" in result.text and "event: token" not in result.text
    with base.state.factory() as db:
        assert db.scalar(select(StoryTurn.run_id)) is None
        assert db.scalar(select(ChatRun.status).where(ChatRun.client_id == "撤销")) == "invalidated"
