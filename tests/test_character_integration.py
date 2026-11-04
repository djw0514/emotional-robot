import asyncio
import json

import httpx
import pytest
from conftest import drain
from emotional_robot.app import create_app
from emotional_robot.characters import bump_context_epoch, resolve_character
from emotional_robot.config import Settings
from emotional_robot.memory import add_memory
from emotional_robot.models import ChatRun, Conversation, Memory, Message, Task
from emotional_robot.providers import CompatibleProvider, DemoProvider
from emotional_robot.security import issue_user
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from starlette.requests import ClientDisconnect


class ObservedDemo(DemoProvider):
    def __init__(self):
        self.generations = []
        self.extractions = []

    async def stream(self, history, memories):
        self.generations.append({"history": history, "memories": memories})
        yield "完整回复"

    def extract(self, text):
        self.extractions.append(text)
        return super().extract(text)


@pytest.fixture
def character_system(tmp_path):
    provider = ObservedDemo()
    settings = Settings(
        _env_file=None,
        provider="demo",
        database_url=f"sqlite:///{tmp_path / 'integration.db'}",
        deletion_ledger_path=tmp_path / "ledger.sqlite",
        model_key_file=tmp_path / "master.key",
        auto_worker=False,
        demo_mode=False,
        embedding_provider="none",
    )
    app = create_app(settings, provider=provider)
    with app.state.factory.begin() as session:
        user_a, token_a = issue_user(session, "来访者甲")
        user_b, token_b = issue_user(session, "来访者乙")
    with TestClient(app) as client:
        yield (
            app,
            client,
            provider,
            user_a.id,
            user_b.id,
            {"Authorization": f"Bearer {token_a}"},
            {"Authorization": f"Bearer {token_b}"},
        )


def default_character(client, headers):
    response = client.get("/v1/characters", headers=headers)
    assert response.status_code == 200, response.text
    return next(row for row in response.json() if row["is_default"])


def new_conversation(client, headers, character_id="companion", **kwargs):
    response = client.post(
        "/v1/conversations", headers=headers, json={"character_id": character_id, **kwargs}
    )
    assert response.status_code == 201, response.text
    return response.json()


def message(client, headers, conversation_id, content="你好", client_id="one", remember=False):
    return client.post(
        f"/v1/conversations/{conversation_id}/messages",
        headers=headers,
        json={"content": content, "client_id": client_id, "remember": remember},
    )


def history(client, headers, cid):
    response = client.get(f"/v1/conversations/{cid}/messages", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def custom_role(client, headers, mode="roleplay"):
    result = client.post(
        "/v1/characters",
        headers=headers,
        json={"name": "另一个角色", "description": "独立背景", "mode": mode},
    )
    assert result.status_code == 201, result.text
    return result.json()


def bind_test_book(client, headers, role, keyword="蓝鲸咖啡"):
    book = client.post(
        "/v1/worldbooks",
        headers=headers,
        json={"name": "整合世界书", "scan_depth": 8, "token_budget": 500},
    ).json()
    entry = client.post(
        f"/v1/worldbooks/{book['id']}/entries",
        headers=headers,
        json={
            "title": "海边小店",
            "keywords": [keyword],
            "content": "蓝鲸咖啡每周一休息，是虚构场景设定。",
            "priority": 150,
        },
    ).json()
    linked = client.put(
        f"/v1/characters/{role['id']}/worldbooks",
        headers=headers,
        json={"revision": role["revision"], "worldbook_ids": [book["id"]]},
    )
    assert linked.status_code == 200, linked.text
    return client.get(f"/v1/worldbooks/{book['id']}", headers=headers).json(), entry


def test_default_card_has_six_fields_and_greeting_is_once_even_after_delete(character_system):
    app, client, _, _, _, a, _ = character_system
    role = default_character(client, a)
    assert role["name"] == "灵幻新隆" and role["mode"] == "roleplay"
    assert all(
        role[name]
        for name in ("name", "description", "personality", "scenario", "first_mes", "mes_example")
    )
    conv = new_conversation(client, a, role["id"])
    assert conv["mode"] == "roleplay"
    first = history(client, a, conv["id"])
    assert len(first) == 1 and first[0]["role"] == "assistant"
    assert first[0]["origin"] == "character_greeting" and "{{user}}" not in first[0]["content"]
    assert history(client, a, conv["id"]) == first
    edited = client.patch(
        f"/v1/characters/{role['id']}",
        headers=a,
        json={"revision": role["revision"], "first_mes": "新的开场白"},
    )
    assert edited.status_code == 200
    assert history(client, a, conv["id"]) == first
    deleted = client.delete(f"/v1/conversations/{conv['id']}/messages/{first[0]['id']}", headers=a)
    assert deleted.status_code == 202
    assert history(client, a, conv["id"]) == []
    assert history(client, a, conv["id"]) == []
    another = new_conversation(client, a, role["id"])
    assert history(client, a, another["id"])[0]["content"] == "新的开场白"
    with app.state.factory() as session:
        assert session.get(Conversation, conv["id"]).greeting_initialized
        greeting = session.get(Message, first[0]["id"])
        assert greeting.deleted and not greeting.memory_allowed


def test_roleplay_neither_reads_real_memory_nor_queues_real_extraction(character_system):
    app, client, provider, _, _, a, _ = character_system
    role = default_character(client, a)
    # A manually entered record exists in this role scope but must not enter RP prompts.
    created = client.post(
        "/v1/memories",
        headers=a,
        json={"character_id": role["id"], "content": "用户真实住在隐藏城市"},
    )
    assert created.status_code == 201
    conv = new_conversation(client, a, role["id"])
    response = message(client, a, conv["id"], "我住在隐藏城市", remember=True)
    assert response.status_code == 200 and "event: completed" in response.text
    assert provider.generations[-1]["memories"] == []
    drain(app)
    assert provider.extractions == []
    with app.state.factory() as session:
        source = session.scalar(
            select(Message).where(Message.conversation_id == conv["id"], Message.role == "user")
        )
        assert not source.memory_allowed
        assert (
            session.scalar(select(func.count()).select_from(Task).where(Task.kind == "extract"))
            == 0
        )


def test_extraction_policy_is_frozen_when_character_default_mode_changes(character_system):
    app, client, provider, _, _, a, _ = character_system
    role = custom_role(client, a, mode="companion")
    conv = new_conversation(client, a, role["id"])
    assert conv["mode"] == "companion"
    assert "event: completed" in message(client, a, conv["id"], "我喜欢绘画", remember=True).text
    changed = client.patch(
        f"/v1/characters/{role['id']}",
        headers=a,
        json={"revision": role["revision"], "mode": "roleplay"},
    )
    assert changed.status_code == 200
    # Delayed work keeps the original companion policy; changing a default cannot
    # reinterpret previously accepted user statements or existing conversations.
    drain(app)
    assert provider.extractions == ["我喜欢绘画"]
    with app.state.factory() as session:
        assert session.get(Conversation, conv["id"]).mode == "companion"
        assert session.scalar(select(Memory).where(Memory.character_id == role["id"])) is not None
    later = new_conversation(client, a, role["id"])
    assert later["mode"] == "roleplay"


def test_real_compatible_provider_receives_assembled_card_and_activated_worldbook(character_system):
    app, client, _, _, _, a, _ = character_system
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"可以，先坐下慢慢说。"}}]}\n\ndata: [DONE]\n\n',
        )

    compatible = CompatibleProvider(
        Settings(_env_file=None, model_api_key="mock-personal-key"),
        transport=httpx.MockTransport(handler),
    )
    app.state.provider_factory = lambda _: compatible
    # The root app was created with a demo injection. A second app shares its
    # isolated DB but uses the real compatible transport code with mocked HTTP.
    with TestClient(
        create_app(
            app.state.settings.model_copy(update={"provider": "compatible"}), provider=compatible
        )
    ) as upstream_client:
        role = default_character(upstream_client, a)
        book, entry = bind_test_book(upstream_client, a, role)
        conv = new_conversation(upstream_client, a, role["id"])
        response = message(upstream_client, a, conv["id"], "蓝鲸咖啡什么时候休息？")
        assert response.status_code == 200 and "event: completed" in response.text
        assert len(sent) == 1 and sent[0]["messages"][0]["role"] == "system"
        system = sent[0]["messages"][0]["content"]
        assert "灵幻新隆" in system and "蓝鲸咖啡每周一休息" in system
        assert "原创风格样例，不是真实历史" in system
        assert sent[0]["messages"][-1]["content"] == "蓝鲸咖啡什么时候休息？"
        assert any(
            m["role"] == "assistant"
            and m["content"] == history(upstream_client, a, conv["id"])[0]["content"]
            for m in sent[0]["messages"]
        )
        manifest = upstream_client.get(f"/v1/conversations/{conv['id']}/context", headers=a).json()
        assert manifest["character_id"] == role["id"]
        assert any(
            item["id"] == entry["id"] and item["book_id"] == book["id"]
            for item in manifest["worldbook_entries"]
        )
        assert manifest["estimated"] is True and manifest["mode"] == "roleplay"
        assert "蓝鲸咖啡每周一休息" not in json.dumps(manifest, ensure_ascii=False)


@pytest.mark.parametrize("change", ["character", "disable_book", "previously_unmatched_keyword"])
def test_configuration_change_blocks_old_client_id_and_hides_stale_manifest(
    character_system, change
):
    _, client, provider, _, _, a, _ = character_system
    role = custom_role(client, a)
    book, entry = bind_test_book(client, a, role, keyword="未提及关键词")
    role = client.get(f"/v1/characters/{role['id']}", headers=a).json()
    conv = new_conversation(client, a, role["id"])
    first = message(client, a, conv["id"])
    assert "event: completed" in first.text
    assert not client.get(f"/v1/conversations/{conv['id']}/context", headers=a).json()[
        "worldbook_entries"
    ]
    count = len(provider.generations)
    assert '"replayed": true' in message(client, a, conv["id"]).text
    if change == "character":
        update = client.patch(
            f"/v1/characters/{role['id']}",
            headers=a,
            json={"revision": role["revision"], "personality": "更简短"},
        )
    elif change == "disable_book":
        update = client.patch(
            f"/v1/worldbooks/{book['id']}",
            headers=a,
            json={"revision": book["revision"], "enabled": False},
        )
    else:
        update = client.patch(
            f"/v1/worldbooks/{book['id']}/entries/{entry['id']}",
            headers=a,
            json={"revision": entry["revision"], "keywords": ["你好"]},
        )
    assert update.status_code == 200, update.text
    assert message(client, a, conv["id"]).status_code == 409
    assert len(provider.generations) == count
    stale = client.get(f"/v1/conversations/{conv['id']}/context", headers=a).json()
    assert stale["stale"] and not stale["worldbook_entries"]
    new = message(client, a, conv["id"], client_id="fresh")
    assert "event: completed" in new.text
    current = client.get(f"/v1/conversations/{conv['id']}/context", headers=a).json()
    assert bool(current["worldbook_entries"]) == (change == "previously_unmatched_keyword")


def test_scene_change_during_generation_prevents_reply_commit(character_system):
    app, _, _, _, _, a, _ = character_system

    class SceneChangingProvider(DemoProvider):
        async def stream(self, history, memories):
            yield "半段预览"
            with app.state.factory.begin() as session:
                conversation = session.scalar(select(Conversation))
                conversation.scene = "新的会话场景"
                conversation.scene_revision += 1
                bump_context_epoch(session, conversation.user_id)
            yield "不可保存的后半段"

    other = create_app(app.state.settings, provider=SceneChangingProvider())
    with TestClient(other) as client:
        conv = new_conversation(client, a)
        response = message(client, a, conv["id"])
        assert "event: error" in response.text and "event: completed" not in response.text
        assert "不可保存的后半段" not in response.text
        assert [row["role"] for row in history(client, a, conv["id"])] == ["user"]
        with app.state.factory() as session:
            run = session.scalar(select(ChatRun).where(ChatRun.conversation_id == conv["id"]))
            assert run.status == "invalidated" and run.content == ""


def test_two_users_and_two_characters_keep_histories_memories_and_context_separate(
    character_system,
):
    _, client, _, _, _, a, b = character_system
    one = custom_role(client, a, mode="companion")
    two = custom_role(client, a, mode="companion")
    foreign = default_character(client, b)
    first = new_conversation(client, a, one["id"])
    second = new_conversation(client, a, two["id"])
    assert (
        client.post(
            "/v1/conversations", headers=a, json={"character_id": foreign["id"]}
        ).status_code
        == 404
    )
    assert client.get(f"/v1/conversations/{first['id']}", headers=b).status_code == 404
    assert client.get(f"/v1/conversations/{first['id']}/context", headers=b).status_code == 404
    assert (
        client.post(
            "/v1/memories",
            headers=a,
            json={"character_id": one["id"], "content": "只有第一角色的记忆"},
        ).status_code
        == 201
    )
    assert (
        len(
            client.get("/v1/memories", headers=a, params={"character_id": one["id"]}).json()[
                "items"
            ]
        )
        == 1
    )
    assert not client.get("/v1/memories", headers=a, params={"character_id": two["id"]}).json()[
        "items"
    ]
    assert [
        row["id"]
        for row in client.get(
            "/v1/conversations", headers=a, params={"character_id": two["id"]}
        ).json()
    ] == [second["id"]]
    assert (
        client.get(f"/v1/conversations/{first['id']}", headers=a).json()["character_id"]
        == one["id"]
    )


def test_deleting_assistant_message_invalidates_cached_replay(character_system):
    _, client, _, _, _, a, _ = character_system
    conv = new_conversation(client, a)
    assert "event: completed" in message(client, a, conv["id"]).text
    assistant = next(row for row in history(client, a, conv["id"]) if row["role"] == "assistant")
    deleted = client.delete(f"/v1/conversations/{conv['id']}/messages/{assistant['id']}", headers=a)
    assert deleted.status_code == 202
    assert message(client, a, conv["id"]).status_code == 409
    assert all(row["id"] != assistant["id"] for row in history(client, a, conv["id"]))


def test_only_explicit_persona_name_overrides_preferred_name_memory(character_system):
    app, _, _, uid, _, a, _ = character_system
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"完成"}}]}\n\ndata: [DONE]\n\n',
        )

    provider = CompatibleProvider(
        Settings(_env_file=None, model_api_key="mock-personal-key"),
        transport=httpx.MockTransport(handler),
    )
    other = create_app(app.state.settings, provider=provider)
    with TestClient(other) as client:
        persona = client.get("/v1/persona", headers=a).json()
        assert persona["name"] == "来访者甲" and not persona["name_explicit"]
        with app.state.factory.begin() as session:
            role = resolve_character(session, uid, "companion")
            memory = add_memory(
                session,
                uid,
                character_id=role.id,
                predicate="preferred_name",
                kind="preference",
                content="用户希望被称为旧称呼",
            )
            memory_id = memory.id

        def ask(client_id):
            conv = new_conversation(client, a)
            result = message(client, a, conv["id"], "我叫什么？", client_id=client_id)
            assert "event: completed" in result.text
            manifest = client.get(f"/v1/conversations/{conv['id']}/context", headers=a).json()
            return sent[-1]["messages"][0]["content"], manifest

        original, original_manifest = ask("original")
        assert "旧称呼" in original and memory_id in original_manifest["memory_ids"]
        description_only = client.patch(
            "/v1/persona",
            headers=a,
            json={"revision": persona["revision"], "description": "喜欢简短回复"},
        )
        assert description_only.status_code == 200
        persona = description_only.json()
        assert persona["name"] == "来访者甲" and not persona["name_explicit"]
        still_default, _ = ask("description-only")
        assert "旧称呼" in still_default
        explicit = client.patch(
            "/v1/persona", headers=a, json={"revision": persona["revision"], "name": "新称呼"}
        )
        assert explicit.status_code == 200 and explicit.json()["name_explicit"]
        rendered, manifest = ask("explicit")
        assert "新称呼" in rendered and "旧称呼" not in rendered
        assert memory_id not in manifest["memory_ids"]
        assert any(
            item.get("id") == memory_id and item["reason"] == "persona_name_override"
            for item in manifest["omitted"]
        )
        # Removing the explicit override reveals the existing confirmed memory;
        # Persona edits never silently rewrite or delete the memory itself.
        cleared = client.patch(
            "/v1/persona", headers=a, json={"revision": explicit.json()["revision"], "name": ""}
        )
        assert cleared.status_code == 200 and not cleared.json()["name_explicit"]
        restored, _ = ask("cleared")
        assert "旧称呼" in restored
        with app.state.factory() as session:
            assert session.get(Memory, memory_id).status == "active"


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_assembled_compatible_stream_disconnect_closes_upstream_in_both_asgi_modes(
    character_system, spec_version
):
    app, _, _, _, _, a, _ = character_system

    class SlowBody(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    bodies = []

    def upstream(_):
        body = SlowBody()
        bodies.append(body)
        return httpx.Response(200, stream=body)

    provider = CompatibleProvider(
        Settings(_env_file=None, model_api_key="mock-secret"),
        transport=httpx.MockTransport(upstream),
    )
    other = create_app(app.state.settings, provider=provider)
    with TestClient(other) as client:
        conv = new_conversation(client, a)
        path = f"/v1/conversations/{conv['id']}/messages"
        body = json.dumps(
            {"content": "你好", "client_id": "disconnect", "remember": False}
        ).encode()

        async def run():
            request_read = False
            disconnected = asyncio.Event()

            async def receive():
                nonlocal request_read
                if not request_read:
                    request_read = True
                    return {"type": "http.request", "body": body, "more_body": False}
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send(event):
                if b"event: token" in event.get("body", b""):
                    if spec_version == "2.4":
                        raise OSError("disconnected")
                    disconnected.set()
                    await asyncio.Event().wait()

            scope = {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": spec_version},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode(),
                "root_path": "",
                "query_string": b"",
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"authorization", a["Authorization"].encode()),
                ],
                "client": ("127.0.0.1", 12345),
                "server": ("127.0.0.1", 8001),
            }
            try:
                await asyncio.wait_for(other(scope, receive, send), timeout=3)
            except ClientDisconnect:
                assert spec_version == "2.4"

        asyncio.run(run())
        assert bodies and all(body.closed for body in bodies)
        with app.state.factory() as session:
            run = session.scalar(select(ChatRun).where(ChatRun.conversation_id == conv["id"]))
            assert run.status == "cancelled" and not run.content
        assert [row["role"] for row in history(client, a, conv["id"])] == ["user"]
