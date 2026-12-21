"""Stable older pages and account-scoped phone tools."""

import time

from conftest import conversation, send
from emotional_robot.models import ChatRun, Conversation, Message
from sqlalchemy import insert, select


def test_history_cursors_are_stable_private_and_independent_of_receipts(system):
    app, client, a, b = system
    first = conversation(client, a)
    other = conversation(client, a)
    private = conversation(client, b)
    assert "event: completed" in send(client, a, first, "第一条", "key").text
    path = f"/v1/conversations/{first}"
    by_id = f"{path}/receipts/key"
    with app.state.factory.begin() as session:
        chat = session.get(Conversation, first)
        uid = chat.user_id
        for chat_id in [first, other]:
            session.get(Conversation, chat_id).created_at = 1.0
        session.execute(
            insert(Conversation),
            [
                {
                    "id": f"chat-{i:03}",
                    "user_id": uid,
                    "character_id": chat.character_id,
                    "created_at": 10.0,
                }
                for i in range(104)
            ],
        )
        # The same timestamp on every entry forces the ID tie-break.
        session.execute(
            insert(Message),
            [
                {
                    "id": f"msg-{i:03}",
                    "user_id": uid,
                    "conversation_id": first,
                    "role": "user",
                    "content": str(i),
                    "created_at": 2200000000.0,
                }
                for i in range(205)
            ],
        )
    head = client.get("/v1/conversations", headers=a).json()
    assert len(head) == 100 and head[0]["id"] == "chat-103"
    tail = client.get("/v1/conversations", headers=a, params={"before_id": head[-1]["id"]}).json()
    assert len(tail) == 6 and len({c["id"] for c in head + tail}) == 106
    assert (
        client.get("/v1/conversations", headers=a, params={"before_id": private}).status_code == 404
    )
    rows = client.get(path + "/messages", headers=a, params={"check_client_id": "key"}).json()
    assert len(rows) == 200 and rows[0]["id"] == "msg-005"
    assert not any(m.get("reply_completed") for m in rows)
    earlier = client.get(path + "/messages", headers=a, params={"before_id": rows[0]["id"]}).json()
    assert len(earlier) == 7 and earlier[-1]["id"] == "msg-004"
    assert len({r["id"] for r in earlier + rows}) == 207
    assert (
        client.get(f"/v1/conversations/{other}/messages?before_id=msg-005", headers=a).status_code
        == 404
    )
    assert client.get(by_id, headers=a).json() == {"status": "completed"}
    assert client.get(by_id, headers=b).status_code == 404
    assert client.get(f"/v1/conversations/{other}/receipts/key", headers=a).json() == {
        "status": "unknown"
    }
    assert client.get("/v1/deletion-preview", headers=a).json() == {
        "conversation_count": 1,
        "reply_count": 1,
    }
    assert client.get("/v1/deletion-preview", headers=b).json() == {
        "conversation_count": 0,
        "reply_count": 0,
    }
    assert client.delete(path + "/messages/msg-005", headers=a).is_success
    assert client.get(by_id, headers=a).json() == {"status": "invalidated"}


def test_effective_limit_matches_required_payload_and_is_private(system):
    _, client, a, b = system
    assert client.get("/v1/me", headers=a).json()["chat_tools_version"] >= 1
    card = next(c for c in client.get("/v1/characters", headers=a).json() if c["is_default"])
    cid = conversation(client, a, card["id"])
    path = f"/v1/conversations/{cid}/limits"
    budget = client.get(path, headers=a).json()
    assert client.get(path, headers=b).status_code == 404
    assert budget["scene_bytes"] >= 1200
    limit = budget["message_bytes"]
    assert 4500 <= limit < 8000
    assert send(client, a, cid, "x" * (limit + 1)).status_code == 422
    response = send(client, a, cid, "x" * limit)
    assert "event: completed" in response.text


def test_receipt_handles_unreaped_old_runs_without_exposing_text(system):
    app, client, a, _ = system
    cid = conversation(client, a)
    send(client, a, cid, "private text", "r")
    with app.state.factory.begin() as db:
        run = db.scalar(select(ChatRun))
        run.status = "running"
        run.created_at = time.time() - 190
    response = client.get(f"/v1/conversations/{cid}/receipts/r", headers=a)
    assert response.json() == {"status": "interrupted"}
