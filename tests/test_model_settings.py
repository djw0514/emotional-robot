import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from conftest import conversation, drain, send
from cryptography.fernet import Fernet
from emotional_robot.app import create_app
from emotional_robot.cli import change_token
from emotional_robot.config import Settings
from emotional_robot.db import make_database
from emotional_robot.ledger import DeletionLedger
from emotional_robot.memory import add_memory
from emotional_robot.migrations.manager import migrate
from emotional_robot.model_check import check_model
from emotional_robot.model_keys import KeyStoreError, ModelKeyStore
from emotional_robot.models import (
    ChatRun,
    Memory,
    Message,
    Task,
    User,
    UserModelCredential,
    UserModelKeyVersion,
)
from emotional_robot.providers import CompatibleProvider, DemoProvider
from emotional_robot.security import issue_user, token_digest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, inspect, select

KEY_A = "sk-synthetic-user-a-never-a-real-key"
KEY_B = "sk-synthetic-user-b-never-a-real-key"
KEY_NEW = "sk-synthetic-replacement-never-a-real-key"
GLOBAL_KEY = "sk-global-env-key-must-not-be-used"


def isolated_settings(tmp_path, **overrides):
    values = {
        "database_url": f"sqlite:///{tmp_path / 'keys.db'}",
        "model_key_file": tmp_path / "model-keys.key",
        "deletion_ledger_path": tmp_path / "deletions.sqlite",
        "provider": "compatible",
        "model_api_key": GLOBAL_KEY,
        "model_base_url": "https://model.example.invalid",
        "auto_worker": False,
        "demo_mode": False,
        "embedding_provider": "none",
    }
    return Settings(_env_file=None, **(values | overrides))


@pytest.fixture
def key_system(tmp_path):
    settings = isolated_settings(tmp_path)
    app = create_app(settings)
    probes, calls = [], []

    async def probe(config):
        probes.append(config.model_api_key.get_secret_value())
        return {"ok": True}

    class RecordingProvider(DemoProvider):
        def __init__(self, config):
            self.key = config.model_api_key.get_secret_value()

        def extract(self, text):
            calls.append(("extract", self.key, text))
            return super().extract(text)

        async def stream(self, history, memories):
            calls.append(("stream", self.key, history[-1]["content"]))
            yield "收到"

    app.state.model_key_probe = probe
    app.state.provider_factory = RecordingProvider
    with app.state.factory.begin() as session:
        user_a, token_a = issue_user(session, "合成用户甲")
        user_b, token_b = issue_user(session, "合成用户乙")
    with TestClient(app, base_url="https://robot.example.invalid") as client:
        yield SimpleNamespace(
            app=app,
            client=client,
            a={"Authorization": f"Bearer {token_a}"},
            b={"Authorization": f"Bearer {token_b}"},
            uid_a=user_a.id,
            uid_b=user_b.id,
            probes=probes,
            calls=calls,
            settings=settings,
        )


def save_key(system, headers, key):
    response = system.client.put("/v1/model-settings", headers=headers, json={"api_key": key})
    assert response.status_code == 200
    assert response.json()["configured"] is True
    assert key not in response.text
    return response


def assert_no_chat_records(app):
    with app.state.factory() as session:
        for model in (Message, Task, ChatRun):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_missing_personal_key_never_uses_global_key_or_writes_chat(key_system):
    system = key_system
    status = system.client.get("/v1/model-settings", headers=system.a).json()
    assert status["configured"] is False and status["can_configure"] is True
    cid = conversation(system.client, system.a)
    response = send(system.client, system.a, cid, "我喜欢绘画")
    assert response.status_code == 409
    assert response.json()["detail"] == "model_key_required"
    assert system.calls == [] and system.probes == []
    assert_no_chat_records(system.app)


@pytest.mark.parametrize("action", ["replace", "delete", "rotate", "revoke"])
def test_change_between_provider_lookup_and_admission_blocks_paid_search(key_system, action):
    system = key_system
    state = system.app.state
    state.settings.model_base_url = "https://api.deepseek.com"
    state.settings.model_name = "deepseek-flash"
    state.settings.web_search_enabled = True
    save_key(system, system.a, KEY_A)
    cid = conversation(system.client, system.a)
    calls = []

    def forbid_request(request):
        calls.append(request.url.path)
        pytest.fail("Stale credentials reached the provider")

    def change_during_lookup(config):
        assert config.model_api_key.get_secret_value() == KEY_A
        if action == "replace":
            state.key_store.save(system.uid_a, SecretStr(KEY_NEW))
        elif action == "delete":
            state.key_store.delete(system.uid_a)
        else:
            change_token(state.factory, state.ledger, system.uid_a, revoke=action == "revoke")
        return CompatibleProvider(config, transport=httpx.MockTransport(forbid_request))

    state.provider_factory = change_during_lookup
    response = send(system.client, system.a, cid, "帮我搜一下轮渡时刻")
    assert response.status_code == 409 and response.json()["detail"] == "model_key_changed"
    assert not calls
    assert_no_chat_records(system.app)


def test_stale_deletion_does_not_remove_a_replacement_key(key_system, monkeypatch):
    system = key_system
    save_key(system, system.a, KEY_A)
    store = system.app.state.key_store
    delete = store.delete

    def replace_before_delete(user_id, **kwargs):
        store.save(user_id, SecretStr(KEY_NEW))
        delete(user_id, **kwargs)

    monkeypatch.setattr(store, "delete", replace_before_delete)
    response = system.client.delete("/v1/model-settings", headers=system.a)
    assert response.status_code == 409 and response.json()["detail"] == "model_key_changed"
    assert store.get(system.uid_a).get_secret_value() == KEY_NEW


def test_compatible_app_starts_with_no_global_key(tmp_path):
    app = create_app(isolated_settings(tmp_path, model_api_key=""))
    with TestClient(app) as client:
        assert client.get("/healthz").json()["provider"] == "compatible"
    assert not app.state.settings.model_key_file.exists()


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_model_settings_require_authentication(key_system, method):
    options = {"json": {"api_key": KEY_A}} if method == "PUT" else {}
    response = key_system.client.request(method, "/v1/model-settings", **options)
    assert response.status_code == 401
    assert key_system.probes == []
    assert not key_system.app.state.key_store.configured(key_system.uid_a)


def test_keys_are_encrypted_owner_bound_and_absent_from_api_exports(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    with system.app.state.factory() as session:
        row = session.get(UserModelCredential, system.uid_a)
        ciphertext = row.encrypted_key
        assert KEY_A not in ciphertext and GLOBAL_KEY not in ciphertext
        assert row.updated_at > 0
    master = system.settings.model_key_file.read_bytes()
    payload = json.loads(Fernet(master).decrypt(ciphertext.encode()))
    assert payload == {"user_id": system.uid_a, "api_key": KEY_A}
    assert KEY_A.encode() not in master
    assert system.app.state.key_store.get(system.uid_a).get_secret_value() == KEY_A
    assert system.app.state.key_store.get(system.uid_b) is None
    for path in ("/v1/model-settings", "/v1/me", "/v1/memory-export"):
        response = system.client.get(path, headers=system.a)
        assert KEY_A not in response.text and ciphertext not in response.text
    assert system.client.get("/v1/model-settings", headers=system.b).json()["configured"] is False
    for path in system.settings.model_key_file.parent.glob("keys.db*"):
        assert KEY_A.encode() not in path.read_bytes()


def test_chat_and_worker_resolve_each_users_own_key(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    save_key(system, system.b, KEY_B)
    for headers, text in ((system.a, "我喜欢绘画"), (system.b, "我喜欢拼图")):
        response = send(system.client, headers, conversation(system.client, headers), text)
        assert "event: completed" in response.text
    drain(system.app)
    assert system.calls == [
        ("stream", KEY_A, "我喜欢绘画"),
        ("stream", KEY_B, "我喜欢拼图"),
        ("extract", KEY_A, "我喜欢绘画"),
        ("extract", KEY_B, "我喜欢拼图"),
    ]
    with system.app.state.factory() as session:
        rows = list(session.scalars(select(Memory)))
        assert {(row.user_id, row.content, row.status) for row in rows} == {
            (system.uid_a, "用户喜欢绘画", "candidate"),
            (system.uid_b, "用户喜欢拼图", "candidate"),
        }
    assert GLOBAL_KEY not in system.probes


def test_valid_replacement_is_used_for_pending_extraction(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    send(system.client, system.a, conversation(system.client, system.a), "我喜欢绘画")
    save_key(system, system.a, KEY_NEW)
    drain(system.app)
    assert system.calls == [("stream", KEY_A, "我喜欢绘画"), ("extract", KEY_NEW, "我喜欢绘画")]
    with system.app.state.factory() as session:
        assert session.scalar(select(func.count()).select_from(UserModelCredential)) == 1


@pytest.mark.parametrize(
    "error,expected_status",
    [("invalid_api_key", 400), ("timeout", 502), ("insufficient_balance", 402)],
)
def test_failed_verification_does_not_replace_saved_key(key_system, error, expected_status):
    system = key_system
    save_key(system, system.a, KEY_A)
    with system.app.state.factory() as session:
        row = session.get(UserModelCredential, system.uid_a)
        before = (row.encrypted_key, row.updated_at)

    async def reject(config):
        assert config.model_api_key.get_secret_value() == KEY_NEW
        return {"ok": False, "error": error, "upstream_body": KEY_NEW + " private upstream text"}

    system.app.state.model_key_probe = reject
    response = system.client.put("/v1/model-settings", headers=system.a, json={"api_key": KEY_NEW})
    assert response.status_code == expected_status
    assert KEY_NEW not in response.text and "upstream" not in response.text
    with system.app.state.factory() as session:
        row = session.get(UserModelCredential, system.uid_a)
        assert (row.encrypted_key, row.updated_at) == before
    assert system.app.state.key_store.get(system.uid_a).get_secret_value() == KEY_A


def test_ciphertext_cannot_be_transplanted_to_another_user(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    with system.app.state.factory.begin() as session:
        ciphertext = session.get(UserModelCredential, system.uid_a).encrypted_key
        session.add(UserModelCredential(user_id=system.uid_b, encrypted_key=ciphertext))
    with pytest.raises(KeyStoreError):
        system.app.state.key_store.get(system.uid_b)
    response = send(system.client, system.b, conversation(system.client, system.b), "你好")
    assert response.status_code == 503
    assert KEY_A not in response.text and ciphertext not in response.text
    assert system.calls == []
    assert_no_chat_records(system.app)
    assert system.app.state.key_store.get(system.uid_a).get_secret_value() == KEY_A


def test_delete_affects_only_owner_and_blocks_queued_extraction(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    save_key(system, system.b, KEY_B)
    cid = conversation(system.client, system.a)
    send(system.client, system.a, cid, "我喜欢绘画")
    system.calls.clear()
    response = system.client.delete("/v1/model-settings", headers=system.a)
    assert response.status_code == 200 and response.json()["configured"] is False
    assert system.app.state.key_store.get(system.uid_a) is None
    assert system.app.state.key_store.get(system.uid_b).get_secret_value() == KEY_B
    blocked = send(system.client, system.a, cid, "新问题", client_id="after-delete")
    assert blocked.status_code == 409
    assert system.app.state.worker.run_once() is True
    assert system.calls == []
    with system.app.state.factory() as session:
        task = session.scalar(select(Task).where(Task.user_id == system.uid_a))
        assert task.status != "completed" and task.error_code == "processing_failed"
        assert session.scalar(select(func.count()).select_from(Message)) == 2
        assert session.scalar(select(func.count()).select_from(Memory)) == 0
    assert system.client.delete("/v1/model-settings", headers=system.a).status_code == 200
    answer = send(
        system.client, system.b, conversation(system.client, system.b), "你好", remember=False
    )
    assert "event: completed" in answer.text
    assert system.calls == [("stream", KEY_B, "你好")]


@pytest.mark.parametrize(
    "base_url,peer,extra_headers,allowed",
    [
        ("https://robot.example.invalid", "192.0.2.8", {}, True),
        ("http://robot.example.invalid", "127.0.0.1", {}, True),
        ("http://robot.example.invalid", "::1", {}, True),
        ("http://127.0.0.1", "192.0.2.8", {}, False),
        ("http://localhost", "192.0.2.8", {}, False),
        ("http://robot.example.invalid", "192.0.2.8", {"X-Forwarded-Proto": "https"}, False),
        (
            "http://robot.example.invalid",
            "192.0.2.8",
            {"Forwarded": "proto=https;for=127.0.0.1"},
            False,
        ),
    ],
)
def test_key_transport_uses_actual_scheme_and_peer(
    key_system, base_url, peer, extra_headers, allowed
):
    system = key_system
    with TestClient(system.app, base_url=base_url, client=(peer, 50321)) as client:
        headers = system.a | extra_headers
        status = client.get("/v1/model-settings", headers=headers).json()
        assert status["requires_https"] is not allowed
        response = client.put("/v1/model-settings", headers=headers, json={"api_key": KEY_A})
    assert response.status_code == (200 if allowed else 400)
    assert len(system.probes) == int(allowed)
    assert system.app.state.key_store.configured(system.uid_a) is allowed


def test_insecure_delete_cannot_remove_an_existing_key(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    with TestClient(system.app, base_url="http://127.0.0.1", client=("192.0.2.9", 50321)) as client:
        response = client.delete(
            "/v1/model-settings", headers=system.a | {"X-Forwarded-Proto": "https"}
        )
    assert response.status_code == 400
    assert system.app.state.key_store.get(system.uid_a).get_secret_value() == KEY_A


@pytest.mark.parametrize("demo_account", [True, False])
def test_demo_account_or_demo_provider_cannot_save_personal_key(tmp_path, demo_account):
    settings = isolated_settings(
        tmp_path,
        demo_mode=demo_account,
        demo_token="synthetic-demo-token",
        provider="compatible" if demo_account else "demo",
    )
    app = create_app(settings)

    async def forbidden_probe(_):
        pytest.fail("Ineligible accounts must be rejected before the upstream probe")

    app.state.model_key_probe = forbidden_probe
    if demo_account:
        # The app lifespan provisions the configured demo account.
        token = settings.demo_token.get_secret_value()
    else:
        with app.state.factory.begin() as session:
            _, token = issue_user(session, "合成用户")
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url="https://robot.example.invalid") as client:
        status = client.get("/v1/model-settings", headers=headers)
        assert status.status_code == 200 and status.json()["can_configure"] is False
        response = client.put("/v1/model-settings", headers=headers, json={"api_key": KEY_A})
        assert response.status_code == (403 if demo_account else 409)
    assert not settings.model_key_file.exists()


@pytest.mark.parametrize(
    "body",
    [
        {"api_key": KEY_A + " " + KEY_B},
        {"api_key": KEY_A * 100},
        {"api_key": {"secret": KEY_A}},
        {"api_key": [KEY_A]},
        {"api_key": KEY_A, "unexpected": KEY_B},
        {"unrecognized": KEY_A},
    ],
)
def test_validation_never_echoes_key_input(key_system, body):
    system = key_system
    response = system.client.put("/v1/model-settings", headers=system.a, json=body)
    assert response.status_code == 422
    assert response.json() == {"detail": "model_key_invalid"}
    assert KEY_A not in response.text and KEY_B not in response.text
    assert system.probes == []
    assert not system.app.state.key_store.configured(system.uid_a)


@pytest.mark.parametrize("extraction_ok", [True, False])
def test_save_waits_for_both_real_probe_calls_without_exposing_upstream(key_system, extraction_ok):
    system = key_system
    requests = []

    def handle(request):
        assert request.headers["Authorization"] == f"Bearer {KEY_A}"
        assert system.app.state.key_store.get(system.uid_a) is None
        body = json.loads(request.content)
        requests.append(body)
        if body.get("stream"):
            return httpx.Response(
                200, text='data: {"choices":[{"delta":{"content":"你好"}}]}\n\ndata: [DONE]\n'
            )
        if not extraction_ok:
            return httpx.Response(401, text=KEY_A + " private upstream error body")
        facts = [
            {
                "content": "用户希望被称为小岚",
                "predicate": "preferred_name",
                "kind": "preference",
                "evidence": "请叫我小岚。",
            }
        ]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"facts": facts})}}]}
        )

    async def probe(config):
        return await check_model(config, transport=httpx.MockTransport(handle))

    system.app.state.model_key_probe = probe
    response = system.client.put("/v1/model-settings", headers=system.a, json={"api_key": KEY_A})
    assert len(requests) == 2
    assert response.status_code == (200 if extraction_ok else 400)
    assert system.app.state.key_store.configured(system.uid_a) is extraction_ok
    assert KEY_A not in response.text and "upstream" not in response.text
    assert_no_chat_records(system.app)


def test_missing_master_key_does_not_regenerate_or_overwrite_credentials(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    with system.app.state.factory() as session:
        ciphertext = session.get(UserModelCredential, system.uid_a).encrypted_key
    system.settings.model_key_file.unlink()
    response = system.client.put("/v1/model-settings", headers=system.a, json={"api_key": KEY_NEW})
    assert response.status_code == 503
    assert KEY_A not in response.text and KEY_NEW not in response.text
    assert not system.settings.model_key_file.exists()
    with system.app.state.factory() as session:
        assert session.get(UserModelCredential, system.uid_a).encrypted_key == ciphertext
    blocked = send(system.client, system.a, conversation(system.client, system.a), "你好")
    assert blocked.status_code == 503
    assert_no_chat_records(system.app)


def test_worker_does_not_send_another_users_message_under_task_owners_key(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    save_key(system, system.b, KEY_B)
    cid = conversation(system.client, system.b)
    with system.app.state.factory.begin() as session:
        message = Message(
            user_id=system.uid_b, conversation_id=cid, role="user", content="我喜欢拼图"
        )
        session.add(message)
        session.flush()
        session.add(
            Task(
                user_id=system.uid_a,
                kind="extract",
                dedupe_key="mismatched-source",
                payload={"message_id": message.id, "requires_confirmation": True},
            )
        )
    drain(system.app)
    assert system.calls == []
    with system.app.state.factory() as session:
        assert session.scalar(select(func.count()).select_from(Memory)) == 0


def test_migration_from_0002_preserves_users_and_memories(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'migration.db'}", initialize=False)
    try:
        assert migrate(engine, "0002_vectors_receipts") == "0002_vectors_receipts"
        with factory.begin() as session:
            user, token = issue_user(session, "升级前用户")
            memory = add_memory(session, user.id, content="需要保留的旧记忆")
            uid, mid = user.id, memory.id
        assert "user_model_credentials" not in inspect(engine).get_table_names()
        assert migrate(engine) == "0009_web_references"
        assert migrate(engine) == "0009_web_references"
        inspector = inspect(engine)
        assert inspector.get_pk_constraint("user_model_credentials")["constrained_columns"] == [
            "user_id"
        ]
        with factory() as session:
            assert session.get(User, uid).token_hash == token_digest(token)
            assert session.get(Memory, mid).content == "需要保留的旧记忆"
            assert session.scalar(select(func.count()).select_from(UserModelCredential)) == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize("initially_configured", [False, True])
def test_delete_during_verification_cannot_be_undone_by_older_put(key_system, initially_configured):
    system = key_system
    if initially_configured:
        save_key(system, system.a, KEY_A)

    async def race():
        verifying, release = asyncio.Event(), asyncio.Event()

        async def delayed_probe(_):
            verifying.set()
            await release.wait()
            return {"ok": True}

        system.app.state.model_key_probe = delayed_probe
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=system.app), base_url="https://robot.example.invalid"
        ) as client:
            pending = asyncio.create_task(
                client.put("/v1/model-settings", headers=system.a, json={"api_key": KEY_NEW})
            )
            try:
                await asyncio.wait_for(verifying.wait(), timeout=3)
                deleted = await client.delete("/v1/model-settings", headers=system.a)
                assert deleted.status_code == 200 and deleted.json()["configured"] is False
            finally:
                release.set()
            return await asyncio.wait_for(pending, timeout=3)

    response = asyncio.run(race())
    assert response.status_code == 409
    assert response.json() == {"detail": "model_key_changed"}
    assert KEY_NEW not in response.text and KEY_A not in response.text
    assert system.app.state.key_store.get(system.uid_a) is None
    assert system.app.state.key_store.version(system.uid_a) == (2 if initially_configured else 1)
    with system.app.state.factory() as session:
        assert session.get(UserModelCredential, system.uid_a) is None
        assert session.get(UserModelKeyVersion, system.uid_a) is not None


def test_concurrent_replacements_reject_stale_verification(key_system):
    system = key_system
    save_key(system, system.a, KEY_A)
    save_key(system, system.b, KEY_B)

    async def race():
        verifying, release = asyncio.Event(), asyncio.Event()

        async def reordered_probe(config):
            if config.model_api_key.get_secret_value() == KEY_NEW:
                verifying.set()
                await release.wait()
            return {"ok": True}

        system.app.state.model_key_probe = reordered_probe
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=system.app), base_url="https://robot.example.invalid"
        ) as client:
            pending = asyncio.create_task(
                client.put("/v1/model-settings", headers=system.a, json={"api_key": KEY_NEW})
            )
            try:
                await asyncio.wait_for(verifying.wait(), timeout=3)
                winner = await client.put(
                    "/v1/model-settings", headers=system.a, json={"api_key": KEY_B}
                )
                assert winner.status_code == 200
            finally:
                release.set()
            return await asyncio.wait_for(pending, timeout=3)

    response = asyncio.run(race())
    assert response.status_code == 409 and response.json()["detail"] == "model_key_changed"
    assert system.app.state.key_store.get(system.uid_a).get_secret_value() == KEY_B
    assert system.app.state.key_store.version(system.uid_a) == 2
    assert system.app.state.key_store.get(system.uid_b).get_secret_value() == KEY_B
    assert system.app.state.key_store.version(system.uid_b) == 1


def test_bootstrap_save_without_expected_version_and_delete_keep_monotonic_version(key_system):
    system = key_system
    store = system.app.state.key_store
    assert store.version(system.uid_a) == 0
    store.save(system.uid_a, SecretStr(KEY_A))
    store.save(system.uid_a, SecretStr(KEY_NEW))
    assert store.version(system.uid_a) == 2
    assert store.get(system.uid_a).get_secret_value() == KEY_NEW
    store.delete(system.uid_a)
    store.delete(system.uid_a)
    assert store.version(system.uid_a) == 4
    assert store.get(system.uid_a) is None
    store.save(system.uid_a, SecretStr(KEY_A), expected_version=4)
    assert store.version(system.uid_a) == 5
    assert store.get(system.uid_a).get_secret_value() == KEY_A


def test_migration_from_0003_preserves_encrypted_credentials(tmp_path):
    engine, factory = make_database(f"sqlite:///{tmp_path / 'v3.db'}", initialize=False)
    try:
        assert migrate(engine, "0003_user_model_keys") == "0003_user_model_keys"
        master = Fernet.generate_key()
        key_file = tmp_path / "old-master.key"
        key_file.write_bytes(master)
        with factory.begin() as session:
            user, _ = issue_user(session, "已有密钥的用户")
            uid = user.id
            encrypted = (
                Fernet(master)
                .encrypt(json.dumps({"user_id": uid, "api_key": KEY_A}).encode())
                .decode()
            )
            session.add(UserModelCredential(user_id=uid, encrypted_key=encrypted))
        assert migrate(engine) == "0009_web_references"
        store = ModelKeyStore(factory, key_file, ledger=DeletionLedger(tmp_path / "ledger.sqlite"))
        assert store.version(uid) == 0
        assert store.get(uid).get_secret_value() == KEY_A
        with factory() as session:
            assert session.get(UserModelCredential, uid).encrypted_key == encrypted
        store.save(uid, SecretStr(KEY_NEW), expected_version=0)
        assert store.version(uid) == 1 and store.get(uid).get_secret_value() == KEY_NEW
    finally:
        engine.dispose()
