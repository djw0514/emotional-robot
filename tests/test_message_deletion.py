import pytest
from conftest import conversation, drain, send
from emotional_robot.backup import backup_sqlite, restore_sqlite
from emotional_robot.db import make_database
from emotional_robot.ledger import replay_deletions
from emotional_robot.message_deletion import request_message_deletion
from emotional_robot.models import Conversation, Memory, Message
from sqlalchemy import select


def test_source_message_delete_clears_memory_and_replay_but_keeps_characters(system):
    app, client, a, b = system
    cid = conversation(client, a)
    send(client, a, cid, "请叫我小荷")
    drain(app)
    mid = client.get(f"/v1/conversations/{cid}/messages", headers=a).json()[0]["id"]
    memory = client.get("/v1/memories", headers=a).json()["items"][0]
    before = client.get("/v1/characters", headers=a).json()
    assert client.delete(f"/v1/conversations/{cid}/messages/{mid}", headers=b).status_code == 404
    result = client.delete(f"/v1/conversations/{cid}/messages/{mid}", headers=a)
    assert result.status_code == 202 and result.json()["affected_memory_count"] == 1
    assert client.get(f"/v1/memories/{memory['id']}", headers=a).status_code == 404
    assert "小荷" not in client.get(f"/v1/conversations/{cid}/messages", headers=a).text
    assert send(client, a, cid, "请叫我小荷").status_code == 409
    assert client.get("/v1/characters", headers=a).json() == before
    with app.state.factory() as session:
        assert session.get(Message, mid).deleted


def test_delete_assistant_prevents_cached_reply_resurrection(system):
    app, client, a, _ = system
    cid = conversation(client, a)
    send(client, a, cid, "你好", remember=False)
    rows = client.get(f"/v1/conversations/{cid}/messages", headers=a).json()
    assistant = rows[-1]["id"]
    assert (
        client.delete(f"/v1/conversations/{cid}/messages/{assistant}", headers=a).status_code == 202
    )
    assert send(client, a, cid, "你好", remember=False).status_code == 409
    assert [
        m["role"] for m in client.get(f"/v1/conversations/{cid}/messages", headers=a).json()
    ] == ["user"]
    assert replay_deletions(app.state.factory, app.state.ledger) == 0


def test_clear_all_chats_is_per_user_and_keeps_setting_data(system):
    _, client, a, b = system
    c1, c2 = conversation(client, a), conversation(client, b)
    send(client, a, c1, "你好", remember=False)
    send(client, b, c2, "你好", remember=False)
    chars = client.get("/v1/characters", headers=a).json()
    books = client.get("/v1/worldbooks", headers=a).json()
    assert client.delete("/v1/conversations", headers=a).status_code == 202
    assert client.get("/v1/conversations", headers=a).json() == []
    assert client.get(f"/v1/conversations/{c1}/messages", headers=a).status_code == 404
    assert len(client.get(f"/v1/conversations/{c2}/messages", headers=b).json()) == 2
    assert client.get("/v1/characters", headers=a).json() == chars
    assert client.get("/v1/worldbooks", headers=a).json() == books


def test_restore_replays_message_deletion_without_any_extracted_memory(system, tmp_path):
    app, client, a, _ = system
    cid = conversation(client, a)
    send(client, a, cid, "仅此消息中的私人片段", remember=False)
    before = tmp_path / "before-message-delete.db"
    backup_sqlite(app.state.settings, before)
    assert client.delete(f"/v1/conversations/{cid}", headers=a).status_code == 202
    restored = tmp_path / "restored-message-delete.db"
    result = restore_sqlite(app.state.settings, before, restored)
    assert result["replayed_deletions"] == 1
    engine, factory = make_database("sqlite:///" + str(restored))
    try:
        with factory() as session:
            assert session.get(Conversation, cid).deleted
            assert all(not m.content for m in session.scalars(select(Message)))
    finally:
        engine.dispose()


def test_journal_fences_rolled_back_message_delete_and_is_idempotent(system):
    app, client, a, _ = system
    cid = conversation(client, a)
    send(client, a, cid, "请叫我小荷")
    drain(app)
    row = client.get(f"/v1/conversations/{cid}/messages", headers=a).json()[0]
    with app.state.factory() as session:
        uid = session.get(Message, row["id"]).user_id
    with pytest.raises(RuntimeError, match="rollback"):
        with app.state.factory.begin() as session:
            request_message_deletion(session, uid, [row["id"]], [], app.state.ledger)
            raise RuntimeError("rollback")
    assert replay_deletions(app.state.factory, app.state.ledger) == 1
    new_cid = conversation(client, a)
    send(client, a, new_cid, "你好", remember=False)
    before = client.get(f"/v1/conversations/{new_cid}/messages", headers=a).json()
    with app.state.factory() as session:
        revisions = list(session.scalars(select(Memory.revision)))
    assert replay_deletions(app.state.factory, app.state.ledger) == 0
    assert client.get(f"/v1/conversations/{new_cid}/messages", headers=a).json() == before
    with app.state.factory() as session:
        assert list(session.scalars(select(Memory.revision))) == revisions
