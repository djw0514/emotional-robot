import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest
from conftest import conversation, send
from emotional_robot.app import create_app
from emotional_robot.models import ChatRun, Message, Task
from emotional_robot.providers import DemoProvider
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update


def test_phone_contract_matches_the_running_routes(system):
    contract = Path(__file__).resolve().parents[1] / "packages/contracts/openapi.json"
    assert system[0].openapi() == json.loads(contract.read_text(encoding="utf-8"))


@contextmanager
def delayed_turn(system):
    """Pause the upstream, leaving the API free to serve a second request."""
    base, _, headers, _ = system
    started, release = threading.Event(), threading.Event()

    class Delayed(DemoProvider):
        async def stream(self, history, memories):
            if history[-1]["content"] == "hello":
                started.set()
                assert await asyncio.to_thread(release.wait, 10)
                yield "第一条回复"
            else:
                yield "第二条回复"

    app = create_app(base.state.settings, provider=Delayed())
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
        first = conversation(client, headers)
        second = conversation(client, headers)
        future = pool.submit(send, client, headers, first, "hello", "slow")
        try:
            assert started.wait(10)
            yield app, client, headers, first, second, future
        finally:
            release.set()


def test_abandoned_stream_cannot_emit_after_replacement(system):
    with delayed_turn(system) as (app, client, h, first, _, pending):
        assert send(client, h, first, "正忙", "blocked").status_code == 409
        with app.state.factory.begin() as db:
            db.execute(
                update(ChatRun)
                .where(ChatRun.client_id == "slow")
                .values(created_at=time.time() - 181)
            )
        assert "event: completed" in send(client, h, first, "接着聊", "new").text
    result = pending.result().text
    assert "event: error" in result and "event: token" not in result
    assert "第一条回复" not in result
    with system[0].state.factory() as db:
        assert db.scalar(select(ChatRun.status).where(ChatRun.client_id == "slow")) == "interrupted"
        assert db.scalars(select(Message.content).where(Message.role == "assistant")).all() == [
            "第二条回复"
        ]


def test_character_state_follows_successful_commit_order_across_conversations(system):
    with delayed_turn(system) as (_, client, h, _, second, pending):
        assert "event: completed" in send(client, h, second, "开心", "quick").text
        before = client.get("/v1/characters/companion/state", headers=h).json()
    assert "event: completed" in pending.result().text
    _, client, h, _ = system
    after = client.get("/v1/characters/companion/state", headers=h).json()
    assert before["values"]["valence"] == 0.45
    assert after["values"]["valence"] == pytest.approx(0.45 * 0.65)
    assert after["revision"] == 2
    assert after["values"]["updated_at"] >= before["values"]["updated_at"]


def test_stream_sql_runs_off_loop_once_per_chunk_and_closes_only_once(system):
    base, _, headers, _ = system
    loop_thread = None
    per_chunk, sql = [], []

    class Counted(DemoProvider):
        async def stream(self, history, memories):
            nonlocal loop_thread
            loop_thread = threading.get_ident()
            for i in range(10):
                start = len(sql)
                yield str(i)
                per_chunk.append(len(sql) - start)

    app = create_app(base.state.settings, provider=Counted())
    engine = app.state.factory.kw["bind"]

    @event.listens_for(engine, "before_cursor_execute")
    def observe(conn, cursor, statement, parameters, context, executemany):
        if loop_thread is not None:
            sql.append((threading.get_ident(), statement))

    with TestClient(app) as client:
        cid = conversation(client, headers)
        response = send(client, headers, cid, "十个分片")
        assert response.text.count("event: token") == 10 and "event: completed" in response.text
    assert len(per_chunk) == 10 and per_chunk == [1] * 10
    assert all(tid != loop_thread for tid, _ in sql)
    assert sum(s.startswith("UPDATE users ") for _, s in sql) == 1


def test_reset_during_other_conversation_cannot_restore_obsolete_state(system):
    with delayed_turn(system) as (_, client, h, _, _, pending):
        reset = client.post("/v1/characters/companion/state/reset", headers=h).json()
    result = pending.result().text
    assert "event: error" in result and "event: token" not in result
    assert system[1].get("/v1/characters/companion/state", headers=h).json() == reset


def test_expired_turn_stops_without_needing_a_second_request(system):
    with delayed_turn(system) as (app, _, _, _, _, pending):
        with app.state.factory.begin() as db:
            db.execute(update(ChatRun).values(created_at=time.time() - 181))
    result = pending.result().text
    assert "event: error" in result and "event: token" not in result
    with system[0].state.factory() as db:
        assert db.scalar(select(ChatRun.status)) == "interrupted"
        assert db.scalar(select(Message.id).where(Message.role == "assistant")) is None


def test_context_limit_rolls_back_then_retry_and_replay_have_no_duplicate_effect(system):
    app, client, h, _ = system
    cid = conversation(client, h)
    text = "猫" * 3000
    assert send(client, h, cid, text).status_code == 422
    with app.state.factory() as db:
        for model in (Message, ChatRun, Task):
            assert db.scalar(select(model.id)) is None
    app.state.settings.model_context_tokens = 16384
    assert "event: completed" in send(client, h, cid, text).text
    # A completed request can be replayed after an upgrade, independent of
    # the current model window and the hard limit on in-flight generation.
    app.state.settings.model_context_tokens = 8192
    with app.state.factory.begin() as db:
        db.execute(update(ChatRun).values(created_at=time.time() - 181))
    assert '"replayed": true' in send(client, h, cid, text).text
    with app.state.factory() as db:
        assert len(db.scalars(select(Task.id)).all()) == 1
        assert len(db.scalars(select(Message.id)).all()) == 2
        assert db.scalar(select(ChatRun.prompt_manifest))["budget"]["context_tokens"] == 16384
    assert client.get("/v1/characters/companion/state", headers=h).json()["revision"] == 1
