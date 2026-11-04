import asyncio
import json

import emotional_robot.providers as providers
import httpx
import pytest
from emotional_robot.config import Settings
from emotional_robot.providers import CompatibleProvider, ProviderError


def provider(handler):
    return CompatibleProvider(
        Settings(provider="compatible", model_api_key="test-secret-not-real"),
        transport=httpx.MockTransport(handler),
    )


def test_deepseek_request_and_stream():
    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-secret-not-real"
        body = json.loads(request.content)
        assert body["model"] == "deepseek-flash" and body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        assert body["thinking"] == {"type": "disabled"}
        assert body["messages"][0]["role"] == "system"
        assert body["messages"][-1] == {"role": "user", "content": "你好"}
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"你好🌱"}}]}\n\ndata: [DONE]\n\n'
        )

    async def consume():
        return [
            text
            async for text in provider(handler).stream([{"role": "user", "content": "你好"}], [])
        ]

    assert asyncio.run(consume()) == ["你好🌱"]


@pytest.mark.parametrize(
    "status,body",
    [
        (429, "sensitive upstream error"),
        (200, 'data: {"choices":[]}\n\n'),
        (200, "data: [DONE]\n\n"),
    ],
)
def test_upstream_error_and_truncation(status, body):
    async def consume():
        return [
            text
            async for text in provider(lambda _: httpx.Response(status, text=body)).stream(
                [{"role": "user", "content": "hi"}], []
            )
        ]

    with pytest.raises(ProviderError) as error:
        asyncio.run(consume())
    assert "sensitive" not in str(error.value) and "test-secret" not in str(error.value)


def test_extraction_requires_verbatim_evidence():
    def handler(_):
        facts = [
            {
                "content": "用户喜欢猫",
                "predicate": "pet",
                "kind": "preference",
                "evidence": "没有说过的句子",
            }
        ]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"facts": facts})}}]}
        )

    assert provider(handler).extract("我喜欢画画") == []


def test_bad_extraction_schema_fails():
    bad = {"choices": [{"message": {"content": '{"facts":[{"oops":1}]}'}}]}
    with pytest.raises(ProviderError):
        provider(lambda _: httpx.Response(200, json=bad)).extract("我喜欢画画")


def test_missing_key_does_not_silently_fall_back():
    with pytest.raises(ValueError):
        CompatibleProvider(Settings(provider="compatible", model_api_key=""))


@pytest.fixture
def retry_delays(monkeypatch):
    recorded = []

    def sync_sleep(delay):
        recorded.append(delay)

    async def async_sleep(delay):
        recorded.append(delay)

    monkeypatch.setattr(providers.time, "sleep", sync_sleep)
    monkeypatch.setattr(providers.asyncio, "sleep", async_sleep)
    return recorded


def successful_response(mode):
    if mode == "extract":
        fact = {
            "content": "用户喜欢画画",
            "predicate": "hobby",
            "kind": "preference",
            "evidence": "我喜欢画画",
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"facts": [fact]})}}]}
        )
    return httpx.Response(
        200, text='data: {"choices":[{"delta":{"content":"只生成一次"}}]}\n\ndata: [DONE]\n\n'
    )


def consume_provider(model, mode):
    if mode == "extract":
        return [fact.content for fact in model.extract("我喜欢画画")]

    async def consume():
        return [part async for part in model.stream([{"role": "user", "content": "你好"}], [])]

    return asyncio.run(consume())


@pytest.mark.parametrize("mode", ["extract", "stream"])
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout])
def test_connection_failures_retry_twice_then_emit_one_result(mode, failure, retry_delays):
    requests = []
    response = successful_response(mode)

    def handler(request):
        requests.append(request)
        if len(requests) < 3:
            raise failure("sensitive network detail", request=request)
        return response

    result = consume_provider(provider(handler), mode)
    assert result == (["用户喜欢画画"] if mode == "extract" else ["只生成一次"])
    assert len(requests) == 3
    assert retry_delays == [0.25, 0.5]
    assert len({request.content for request in requests}) == 1
    assert all(request.headers["Authorization"] == "Bearer test-secret-not-real" for request in requests)
    assert response.is_closed


@pytest.mark.parametrize("mode", ["extract", "stream"])
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout])
def test_three_connection_failures_stop_without_a_fourth_attempt(mode, failure, retry_delays):
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        raise failure("sensitive network detail", request=request)

    with pytest.raises(ProviderError) as error:
        consume_provider(provider(handler), mode)
    assert attempts == 3
    assert retry_delays == [0.25, 0.5]
    assert isinstance(error.value.__cause__, failure)
    assert "sensitive" not in str(error.value)
    assert "test-secret" not in str(error.value)


@pytest.mark.parametrize("mode", ["extract", "stream"])
@pytest.mark.parametrize("status", [401, 429, 503])
def test_http_error_status_is_never_retried(mode, status, retry_delays):
    attempts = 0
    response = httpx.Response(status, text="sensitive upstream error")

    def handler(_):
        nonlocal attempts
        attempts += 1
        return response

    with pytest.raises(ProviderError) as error:
        consume_provider(provider(handler), mode)
    assert attempts == 1
    assert retry_delays == []
    assert isinstance(error.value.__cause__, httpx.HTTPStatusError)
    assert error.value.__cause__.response.status_code == status
    assert response.is_closed


@pytest.mark.parametrize("mode", ["extract", "stream"])
@pytest.mark.parametrize(
    "failure", [httpx.ReadError, httpx.ReadTimeout, httpx.WriteError, httpx.PoolTimeout]
)
def test_non_connection_transport_errors_are_not_retried(mode, failure, retry_delays):
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        raise failure("not a connect failure", request=request)

    with pytest.raises(ProviderError) as error:
        consume_provider(provider(handler), mode)
    assert attempts == 1
    assert retry_delays == []
    assert isinstance(error.value.__cause__, failure)


@pytest.mark.parametrize("failure", [httpx.ReadError, httpx.ConnectError, httpx.ConnectTimeout])
def test_extraction_body_errors_are_not_treated_as_connection_attempts(failure, retry_delays):
    class BrokenBody(httpx.SyncByteStream):
        closed = False

        def __iter__(self):
            yield b'{"choices":['
            raise failure("response body failed")

        def close(self):
            self.closed = True

    body = BrokenBody()
    attempts = 0

    def handler(_):
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, stream=body)

    with pytest.raises(ProviderError) as error:
        provider(handler).extract("我喜欢画画")
    assert isinstance(error.value.__cause__, failure)
    assert attempts == 1
    assert retry_delays == []
    assert body.closed


@pytest.mark.parametrize("failure", [httpx.ReadError, httpx.ConnectError, httpx.ConnectTimeout])
def test_partial_stream_body_errors_never_repeat_tokens_or_retry(failure, retry_delays):
    class BrokenBody(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
            raise failure("response body failed")

        async def aclose(self):
            self.closed = True

    body = BrokenBody()
    attempts = 0
    received = []

    def handler(_):
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, stream=body)

    async def consume():
        async for part in provider(handler).stream([{"role": "user", "content": "你好"}], []):
            received.append(part)

    with pytest.raises(ProviderError) as error:
        asyncio.run(consume())
    assert isinstance(error.value.__cause__, failure)
    assert received == ["partial"]
    assert attempts == 1
    assert retry_delays == []
    assert body.closed


def test_cancellation_during_connect_backoff_stops_retrying(monkeypatch):
    attempts = 0

    def handler(request):
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("connect failed", request=request)

    async def cancel(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(providers.asyncio, "sleep", cancel)
    with pytest.raises(asyncio.CancelledError):
        consume_provider(provider(handler), "stream")
    assert attempts == 1
