import asyncio
import json

import httpx
import pytest
from conftest import conversation, send
from emotional_robot.app import create_app
from emotional_robot.models import ChatRun, Memory
from emotional_robot.providers import DemoProvider, ProviderError
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.requests import ClientDisconnect


def parse_events(text):
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def test_sse_protocol_and_idempotency(system):
    _, client, a, _ = system
    cid = conversation(client, a)
    first = send(client, a, cid, "你好")
    assert first.headers["content-type"].startswith("text/event-stream")
    events = parse_events(first.text)
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert len({e["request_id"] for e in events}) == 1
    second = send(client, a, cid, "你好")
    assert '"replayed": true' in second.text
    assert len(client.get(f"/v1/conversations/{cid}/messages", headers=a).json()) == 2
    assert send(client, a, cid, "different").status_code == 409


def test_history_confirms_only_the_requested_completed_turn(system):
    _, client, a, b = system
    cid = conversation(client, a)
    other = conversation(client, a)
    path = f"/v1/conversations/{cid}/messages"
    for request_id in ("first", "second"):
        assert "event: completed" in send(client, a, cid, "相同内容", request_id).text
    normal = client.get(path, headers=a).json()
    assert all("reply_completed" not in row and "client_id" not in row for row in normal)
    check = {"check_client_id": "second"}
    checked = client.get(path, headers=a, params=check).json()
    assert [row["id"] for row in checked if row.get("reply_completed")] == [normal[2]["id"]]
    assert client.get(path, headers=b, params=check).status_code == 404
    assert client.get(path, headers=a, params={"check_client_id": "unknown"}).json() == normal
    assert client.get(path, headers=a, params={"check_client_id": "a" * 101}).status_code == 422
    send(client, a, other, "其他会话", "third")
    assert client.get(path, headers=a, params={"check_client_id": "third"}).json() == normal
    # A deletion also invalidates previous completions in this account.
    assert client.delete(f"{path}/{normal[0]['id']}", headers=a).is_success
    after = client.get(path, headers=a, params=check).json()
    assert any(row["id"] == normal[2]["id"] for row in after)
    assert all("reply_completed" not in row for row in after)


def test_model_failure_is_not_fake_success(system):
    app, _, a, _ = system

    class Broken(DemoProvider):
        async def stream(self, history, memories):
            yield "半句话"
            raise ProviderError("network_failure")

    other = create_app(app.state.settings, provider=Broken())
    with TestClient(other) as client:
        cid = conversation(client, a)
        response = send(client, a, cid, "你好")
        assert "event: error" in response.text
        assert "event: completed" not in response.text
        rows = client.get(
            f"/v1/conversations/{cid}/messages", headers=a, params={"check_client_id": "message-1"}
        ).json()
        assert len(rows) == 1 and "reply_completed" not in rows[0]


def test_model_balance_error_is_specific_and_does_not_save_a_reply(system):
    from emotional_robot.config import Settings
    from emotional_robot.providers import CompatibleProvider

    app, _, a, _ = system
    provider = CompatibleProvider(
        Settings(_env_file=None, model_api_key="synthetic-secret"),
        transport=httpx.MockTransport(
            lambda _: httpx.Response(402, text="private billing details")
        ),
    )
    other = create_app(app.state.settings, provider=provider)
    with TestClient(other) as client:
        cid = conversation(client, a)
        response = send(client, a, cid, "你好", remember=False)
        events = parse_events(response.text)
        assert events[-1]["code"] == "model_balance_insufficient"
        assert "余额不足" in events[-1]["message"]
        assert "private billing" not in response.text and "synthetic-secret" not in response.text
        assert "event: completed" not in response.text
        assert len(client.get(f"/v1/conversations/{cid}/messages", headers=a).json()) == 1
        with other.state.factory() as session:
            assert session.scalar(select(ChatRun.status)) == "failed"


def test_deletion_during_generation_cancels_output(system):
    app, _, a, _ = system

    class DeleteDuringStream(DemoProvider):
        async def stream(self, history, memories):
            from emotional_robot.memory import request_deletion

            with app.state.factory.begin() as session:
                request_deletion(session, session.get(Memory, memories[0]["id"]))
            yield "这句不能出现"

    other = create_app(app.state.settings, provider=DeleteDuringStream())
    with TestClient(other) as client:
        client.post("/v1/memories", headers=a, json={"content": "用户喜欢咖啡"})
        response = send(client, a, conversation(client, a), "我喜欢什么？")
        assert "这句不能出现" not in response.text
        assert "event: error" in response.text


def test_database_survives_app_restart(system):
    app, client, a, _ = system
    item = client.post("/v1/memories", headers=a, json={"content": "喜欢绘画"}).json()
    restarted = create_app(app.state.settings)
    with TestClient(restarted) as second:
        assert second.get(f"/v1/memories/{item['id']}", headers=a).json()["content"] == "喜欢绘画"


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
@pytest.mark.parametrize("disconnect_at", ["headers", "accepted", "token"])
def test_disconnect_releases_conversation_without_fake_completion(
    system, spec_version, disconnect_at
):
    app, _, headers, _ = system

    class SlowProvider(DemoProvider):
        closed = False

        async def stream(self, history, memories):
            try:
                yield "半句话"
                if history[-1]["content"] == "你好":
                    await asyncio.sleep(60)
            finally:
                self.closed = True

    provider = SlowProvider()
    other = create_app(app.state.settings, provider=provider)
    with TestClient(other) as client:
        cid = conversation(client, headers)
        path = f"/v1/conversations/{cid}/messages"
        body = json.dumps({"content": "你好", "client_id": "disconnected"}).encode()

        async def disconnect():
            request_read = False
            disconnected = asyncio.Event()
            sent = []

            async def receive():
                nonlocal request_read
                if not request_read:
                    request_read = True
                    return {"type": "http.request", "body": body, "more_body": False}
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send_event(message):
                sent.append(message)
                should_disconnect = (
                    message["type"] == "http.response.start"
                    if disconnect_at == "headers"
                    else f"event: {disconnect_at}".encode() in message.get("body", b"")
                )
                if should_disconnect:
                    if spec_version == "2.4":
                        raise OSError("client disconnected")
                    disconnected.set()
                    # Socket backpressure lets the disconnect listener cancel send(),
                    # while the response generator is suspended at its most recent yield.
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
                    (b"authorization", headers["Authorization"].encode()),
                ],
                "client": ("127.0.0.1", 10001),
                "server": ("127.0.0.1", 8001),
            }
            try:
                await asyncio.wait_for(other(scope, receive, send_event), timeout=3)
            except ClientDisconnect:
                assert spec_version == "2.4"
            with other.state.factory() as session:
                run = session.scalar(select(ChatRun).where(ChatRun.conversation_id == cid))
                status = run.status
            return sent, status, provider.closed

        sent, status, provider_closed = asyncio.run(disconnect())
        assert status == "cancelled"
        if disconnect_at == "token":
            assert provider_closed, "the upstream stream must close before the response returns"
        assert not any(b"event: completed" in message.get("body", b"") for message in sent)
        history = client.get(path, headers=headers).json()
        assert [message["role"] for message in history] == ["user"]
        assert send(client, headers, cid, "你好", client_id="disconnected").status_code == 409
        recovered = send(client, headers, cid, "下一条", client_id="recovered")
        assert recovered.status_code == 200
        assert "event: completed" in recovered.text
        assert len(client.get(path, headers=headers).json()) == 3
