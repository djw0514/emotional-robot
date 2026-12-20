import secrets

from emotional_robot.app import create_app
from emotional_robot.config import Settings
from emotional_robot.security import issue_user
from fastapi.testclient import TestClient
from pydantic import SecretStr


def demo_settings(tmp_path):
    return Settings(
        _env_file=None,
        provider="demo",
        embedding_provider="none",
        database_url=f"sqlite:///{tmp_path / 'demo.db'}",
        auto_worker=False,
        demo_mode=True,
        demo_token=SecretStr(secrets.token_urlsafe(32)),
        deletion_ledger_path=tmp_path / "deletions.sqlite",
    )


def test_disabling_demo_rejects_persisted_demo_account(tmp_path):
    settings = demo_settings(tmp_path)
    headers = {"Authorization": "Bearer " + settings.demo_token.get_secret_value()}
    with TestClient(create_app(settings)) as client:
        assert client.get("/v1/me", headers=headers).status_code == 200
    with TestClient(create_app(settings.model_copy(update={"demo_mode": False}))) as client:
        assert client.get("/v1/me", headers=headers).status_code == 401


def test_demo_token_rotation_rejects_previous_token_and_preserves_regular_logins(tmp_path):
    settings = demo_settings(tmp_path)
    old = {"Authorization": "Bearer " + settings.demo_token.get_secret_value()}
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/v1/me", headers=old).status_code == 200
        with app.state.factory.begin() as session:
            _, personal = issue_user(session, "普通测试用户")
    new_token = secrets.token_urlsafe(32)
    rotated = settings.model_copy(update={"demo_token": SecretStr(new_token)})
    with TestClient(create_app(rotated)) as client:
        assert client.get("/v1/me", headers=old).status_code == 401
        for token in (new_token, personal):
            response = client.get("/v1/me", headers={"Authorization": "Bearer " + token})
            assert response.status_code == 200
