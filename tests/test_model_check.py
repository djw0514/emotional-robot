import asyncio
import json

import httpx
import pytest
from emotional_robot.config import Settings
from emotional_robot.model_check import check_model


def settings(**overrides):
    return Settings(_env_file=None, model_api_key="check-secret", **overrides)


def test_probe_uses_stream_and_extraction_without_exposing_content():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if body.get("stream"):
            return httpx.Response(
                200, text='data: {"choices":[{"delta":{"content":"你好"}}]}\n\ndata: [DONE]\n'
            )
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

    result = asyncio.run(check_model(settings(), transport=httpx.MockTransport(handler)))
    assert result["ok"] and result["stream_ok"] and result["extraction_ok"]
    assert len(calls) == 2 and result["first_token_seconds"] is not None
    assert "check-secret" not in json.dumps(result)
    assert "你好" not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize(
    "status,expected",
    [(401, "invalid_api_key"), (402, "insufficient_balance"), (429, "rate_limited")],
)
def test_probe_redacts_upstream_error(status, expected):
    result = asyncio.run(
        check_model(
            settings(),
            transport=httpx.MockTransport(
                lambda _: httpx.Response(status, text="check-secret upstream private details")
            ),
        )
    )
    assert result["error"] == expected and not result["ok"]
    assert "check-secret" not in json.dumps(result)


def test_probe_missing_key_never_calls_service():
    def unexpected(_):
        pytest.fail("Missing key must not reach the network")

    result = asyncio.run(
        check_model(
            Settings(_env_file=None, model_api_key=""), transport=httpx.MockTransport(unexpected)
        )
    )
    assert result["error"] == "missing_api_key"
