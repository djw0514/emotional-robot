import time
from unittest.mock import Mock

import pytest
from conftest import conversation, drain, send
from emotional_robot.models import Message, Task, User
from emotional_robot.worker import Worker
from sqlalchemy import event, select


def set_memory(client, headers, enabled):
    response = client.patch(
        "/v1/memory-settings", headers=headers, json={"memory_enabled": enabled}
    )
    assert response.status_code == 200


def test_pause_drops_old_extractions_across_resume_without_affecting_others(system):
    app, client, a, b = system
    cid = conversation(client, a)
    send(client, a, cid, "我喜欢咖啡")
    send(client, b, conversation(client, b), "我喜欢猫")
    set_memory(client, a, False)
    set_memory(client, a, True)
    send(client, a, cid, "我喜欢橘子", client_id="new")

    provider = Mock(wraps=app.state.worker.provider)
    app.state.worker.provider_resolver = lambda _: provider
    drain(app)
    assert [c.args[0] for c in provider.extract.call_args_list] == ["我喜欢猫", "我喜欢橘子"]
    assert len(client.get("/v1/memories", headers=a).json()["items"]) == 1
    assert len(client.get("/v1/memories", headers=b).json()["items"]) == 1
    assert "我喜欢咖啡" in client.get(f"/v1/conversations/{cid}/messages", headers=a).text


@pytest.mark.parametrize("attempts", [0, 2])
def test_pause_cancels_delayed_and_failed_retries(system, attempts):
    app, client, a, _ = system
    send(client, a, conversation(client, a), "我喜欢咖啡")
    with app.state.factory.begin() as session:
        task = session.scalar(select(Task))
        task.attempts = attempts
        tid = task.id
    provider = Mock()
    provider.extract.side_effect = RuntimeError("synthetic failure")
    app.state.worker.provider_resolver = lambda _: provider
    assert app.state.worker.run_once()
    assert client.get("/v1/tasks", headers=a).json()[0]["status"] == (
        "pending" if attempts == 0 else "failed"
    )

    set_memory(client, a, False)
    set_memory(client, a, True)
    assert client.post(f"/v1/tasks/{tid}/retry", headers=a).status_code == 409
    task = client.get("/v1/tasks", headers=a).json()[0]
    assert task["status"] == "completed" and task["error_code"] is None
    assert not app.state.worker.run_once()
    provider.extract.assert_called_once()


@pytest.mark.parametrize("disabled", ["account", "message", "legacy_resume"])
def test_recheck_legacy_tasks_before_provider_lookup(system, disabled):
    app, client, a, _ = system
    send(client, a, conversation(client, a), "我喜欢猫")
    with app.state.factory.begin() as session:
        task = session.scalar(select(Task))
        if disabled in {"account", "legacy_resume"}:
            session.get(User, task.user_id).memory_enabled = False
        else:
            session.get(Message, task.payload["message_id"]).memory_allowed = False
    if disabled == "legacy_resume":
        set_memory(client, a, True)
    resolver = Mock()
    app.state.worker.provider_resolver = resolver
    drain(app)
    resolver.assert_not_called()
    assert client.get("/v1/tasks", headers=a).json()[0]["status"] == "completed"


@pytest.mark.parametrize("pause_at", ["resolution", "extraction", "error"])
def test_pause_and_resume_while_worker_is_active(system, pause_at):
    app, client, a, _ = system
    send(client, a, conversation(client, a), "我喜欢咖啡")
    worker = app.state.worker
    provider = Mock()

    def pause_and_resume():
        set_memory(client, a, False)
        set_memory(client, a, True)

    def resolve(user_id):
        if pause_at == "resolution":
            pause_and_resume()
        return provider

    def extract(source):
        pause_and_resume()
        if pause_at == "error":
            raise RuntimeError("synthetic failure")
        return worker.provider.extract(source)

    worker.provider_resolver = resolve
    provider.extract.side_effect = extract
    assert worker.run_once()
    assert provider.extract.call_count == (0 if pause_at == "resolution" else 1)
    assert client.get("/v1/memories", headers=a).json()["items"] == []
    task = client.get("/v1/tasks", headers=a).json()[0]
    assert task["status"] == "completed" and task["error_code"] is None


@pytest.mark.parametrize("fail", [False, True])
def test_worker_cannot_overwrite_new_lease_even_if_attempt_count_matches(system, fail):
    app, client, a, _ = system
    send(client, a, conversation(client, a), "我喜欢猫")
    worker = app.state.worker
    provider = Mock()

    def replace_lease(source):
        # Manual retries reset attempts, so the counter alone cannot identify the owner.
        with app.state.factory.begin() as session:
            task = session.scalar(select(Task))
            task.lease_until = time.time() + 300
        if fail:
            raise RuntimeError("stale worker")
        return worker.provider.extract(source)

    worker.provider_resolver = lambda _: provider
    provider.extract.side_effect = replace_lease
    assert worker.run_once()
    task = client.get("/v1/tasks", headers=a).json()[0]
    assert task["status"] == "running" and task["error_code"] is None
    assert client.get("/v1/memories", headers=a).json()["items"] == []


def test_delete_keeps_priority_and_remains_runnable_when_paused(system):
    app, client, a, b = system
    send(client, b, conversation(client, b), "我喜欢咖啡")
    item = client.post("/v1/memories", headers=a, json={"content": "我喜欢猫"}).json()
    job = client.delete(f"/v1/memories/{item['id']}", headers=a).json()
    set_memory(client, a, False)
    assert app.state.worker.run_once()
    assert client.get(f"/v1/deletion-jobs/{job['id']}", headers=a).json()["status"] == "completed"
    assert client.get("/v1/tasks", headers=b).json()[0]["status"] == "pending"


def test_idle_poll_is_one_read_without_write_lock(system):
    app, client, a, _ = system
    send(client, a, conversation(client, a), "我喜欢咖啡")
    with app.state.factory.begin() as session:
        task = session.scalar(select(Task))
        task.available_at = time.time() + 300
        engine = session.get_bind()
    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert not app.state.worker.run_once()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(statements) == 1
    assert statements[0].lstrip().upper().startswith("SELECT")


def test_idle_delay_is_bounded_and_resets_after_work():
    worker = Worker(None, None, interval=0.5)
    worker.run_once = Mock(side_effect=[False, False, False, False, True, False])
    delays = []

    def record_delay(delay):
        delays.append(delay)
        if len(delays) == 6:
            worker.stop_event.set()

    worker.stop_event.wait = record_delay
    worker.start()
    worker.thread.join(timeout=2)
    worker.stop()
    assert delays == [0.5, 1, 2, 2, 0.1, 0.5]
