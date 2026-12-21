"""Protocol fixtures for DeepSeek's Search and Chat Completions web tools."""

import asyncio
import json

import httpx
import pytest
from emotional_robot.config import Settings
from emotional_robot.deepseek_web import (
    MAX_QUERY_CHARS,
    search,
    stream_auto,
    supports_web,
    validate_query,
    validate_web_input,
)
from emotional_robot.model_check import failure_code
from emotional_robot.providers import CompatibleProvider, ProviderError

URL = "https://example.org/article?lang=zh"
SOURCE = {"title": "研究进展", "url": URL}
MESSAGES = [{"role": "user", "content": "最新进展？"}]


def provider(handler, **overrides):
    options = {
        "_env_file": None,
        "provider": "compatible",
        "model_name": "deepseek-flash",
        "model_base_url": "https://api.deepseek.com",
        "model_api_key": "synthetic-key",
        "web_search_enabled": True,
        **overrides,
    }
    return CompatibleProvider(Settings(**options), transport=httpx.MockTransport(handler))


async def collect(model, messages=MESSAGES):
    return [item async for item in stream_auto(model, messages)]


def sse(*choices, done=True):
    chunks = [{"choices": [choice]} for choice in choices]
    chunks.append({"choices": [], "usage": {"server_tool_use": {"tool_search": 1}}})
    body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
    return httpx.Response(200, text=body + ("data: [DONE]\n\n" if done else ""))


def finish(text="回答", **metadata):
    return {"finish_reason": "stop", "delta": {"content": text, **metadata}}


def progress(kind, call):
    return {"server_tool_event": {"type": kind, "step": 0, "call": call}, "delta": {}}


@pytest.mark.parametrize(
    "settings",
    [
        {"web_search_enabled": False},
        {"model_name": "other"},
        {"model_base_url": "https://api.deepseek.com.example.org"},
        {"model_base_url": "https://other@api.deepseek.com"},
        {"model_base_url": "https://api.deepseek.com/proxy"},
        {"model_base_url": "https://api.deepseek.com/v1?arg=true"},
    ],
)
def test_never_send_unknown_provider_credentials_to_deepseek(settings):
    model = provider(lambda _: pytest.fail("unexpected request"), **settings)
    assert not supports_web(model.settings)
    with pytest.raises(ProviderError):
        asyncio.run(search(model, "公开资料"))
    with pytest.raises(ProviderError):
        asyncio.run(collect(model))


@pytest.mark.parametrize(
    "value",
    [
        "https://localhost:8020/path",
        "http://example.org/",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://example.local/config",
        "https://u:p@example.org/",
        "https://example.org/?auth=private",
        "https://example.org/?%74oken=private",
        "https://example.org/?X-Amz-Signature=private",
        "https://example.org/%0Asecret",
        "模拟 token: do-not-share",
        "测试密码是测试字符串",
        "模拟手机号为00000000000",
        "Bearer synthetic-credential",
    ],
)
def test_private_looking_input_rejected_before_any_request(value):
    model = provider(lambda _: pytest.fail("unexpected request"))
    with pytest.raises(ValueError, match="invalid_web_query"):
        asyncio.run(search(model, value))
    with pytest.raises(ValueError):
        validate_web_input("请读一下 " + value)


def test_query_bounds_and_chinese_links():
    for query in (" ", "查" * (MAX_QUERY_CHARS + 1)):
        with pytest.raises(ValueError):
            validate_query(query)
    assert validate_query(" site:example.org 北京天气  ") == "site:example.org 北京天气"
    validate_web_input("读一下（https://example.org/内容），告诉我结果。")
    validate_web_input("https://example.org/task-progress-management")


def test_explicit_search_posts_minimal_body_and_filters_untrusted_results():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        assert json.loads(request.content) == {
            "query": "最新进展",
            "count": 5,
            "need_content": False,
        }
        rows = [
            {"url": "https://example.org/?token=private", "snippet": "不可展示"},
            {"url": "javascript:alert('x')", "snippet": "不可展示"},
            {**SOURCE, "snippet": "正文\n 片段", "content": "整篇敏感文章"},
            {**SOURCE, "snippet": "重复"},
            {"url": "https://example.org/b", "title": "\u202e标题", "summary": "很长" * 400},
            *({"url": f"https://example.org/{i}", "snippet": f"资料{i}"} for i in range(10)),
        ]
        return httpx.Response(200, json={"results": rows})

    model = provider(handler, model_base_url="https://api.deepseek.com/v1/")
    results = asyncio.run(search(model, "最新进展"))
    assert calls == ["https://api.deepseek.com/v1/tools/search"]
    assert len(results) == 5
    assert results[0] == {**SOURCE, "snippet": "正文 片段"}
    assert results[1]["title"] == "标题" and len(results[1]["snippet"]) <= 320
    assert "整篇敏感文章" not in str(results) and "不可展示" not in str(results)


def test_search_distinguishes_no_results_timeout_oversize_and_balance():
    empty = provider(lambda _: httpx.Response(200, json={"results": []}))
    assert asyncio.run(search(empty, "查询")) == []
    calls = []

    def timeout(request):
        calls.append(1)
        raise httpx.ReadTimeout("private")

    for handler in [
        timeout,
        lambda _: httpx.Response(200, json={"results": "private"}),
        lambda _: httpx.Response(200, content=b" " * 300_000 + b'{"results":[]}'),
        lambda _: httpx.Response(200, json={"error": "private"}),
    ]:
        with pytest.raises(ProviderError, match="^web_unavailable$"):
            asyncio.run(search(provider(handler), "查询"))
    assert calls == [1]
    for task in (collect, lambda model: search(model, "查询")):
        with pytest.raises(ProviderError, match="^web_unavailable$") as error:
            asyncio.run(task(provider(lambda _: httpx.Response(402, text="private"))))
        assert failure_code(error.value) == "insufficient_balance"


def test_auto_tools_progress_and_citations_come_only_from_verified_results():
    first = {"url": "https://example.org/first", "title": "另一个结果"}
    action = {"type": "search", "queries": ["private"]}
    call = {
        "type": "deepseek_web_search",
        "kind": "search",
        "action": action,
        "status": "completed",
        "sources": [first, {**SOURCE, "snippet": "private"}],
    }
    notes = [
        {"type": "url_citation", "url_citation": {"url": url, "title": "private"}}
        for url in ("https://example.org/unknown", URL, URL)
    ]

    def handler(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        data = json.loads(request.content)
        assert data["tools"] == [{"type": "deepseek_web_search"}]
        assert data["thinking"] == {"type": "disabled"} and data["stream"]
        assert data["messages"] == MESSAGES
        assert "tool_choice" not in data
        return sse(
            progress("call_started", {"action": action}),
            progress("call_completed", call),
            {"delta": {"reasoning_content": "private"}},
            {"delta": {"content": "第一句"}},
            finish("第二句", server_tool_calls=[{"calls": [call]}], annotations=notes),
        )

    assert asyncio.run(collect(provider(handler))) == [
        {"status": "searching"},
        "第一句",
        "第二句",
        {"status": "ready", "sources": [SOURCE]},
    ]


def test_auto_read_url_only_final_delta_no_signature_or_reasoning():
    call = {
        "status": "completed",
        "kind": "read_link",
        "action": {"type": "read_link", "url": URL},
        "page": {**SOURCE, "published_at": "2026-12-20"},
        "signature": "private",
    }
    steps = [{"calls": [call], "reasoning_content": "private"}]

    def handler(request):
        data = json.loads(request.content)
        assert data["tools"] == [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}]
        return sse(progress("call_started", call), finish(server_tool_calls=steps))

    messages = [{"role": "user", "content": "阅读 " + URL}]
    assert asyncio.run(collect(provider(handler), messages)) == [
        {"status": "reading"},
        "回答",
        {"status": "ready", "sources": [SOURCE]},
    ]


def test_auto_distinguishes_unused_failed_and_unsafe_sources():
    no_web = provider(lambda _: sse(finish()))
    assert asyncio.run(collect(no_web)) == ["回答", {"status": "unused"}]
    for call in [
        {"status": "failed", "sources": [SOURCE]},
        {"status": "completed", "sources": []},
        {"status": "completed", "page": {"url": "https://localhost/"}},
    ]:
        response = sse(progress("call_completed", call), finish())
        assert asyncio.run(collect(provider(lambda _, response=response: response))) == [
            "回答",
            {"status": "failed"},
        ]


@pytest.mark.parametrize(
    "response",
    [
        sse(finish(), done=False),
        sse({"delta": {"content": "partial"}}),
        sse({"delta": {"content": "cut off"}, "finish_reason": "length"}),
        sse(finish("")),
        sse(finish(), finish()),
        sse(finish(server_tool_calls=[{"calls": ["malformed"]}])),
        httpx.Response(200, text='data: {"error":"private","choices":[]}\n\n'),
        httpx.Response(200, text="data: invalid\n\ndata: [DONE]\n\n"),
    ],
)
def test_auto_fails_closed_on_malformed_or_incomplete_stream(response):
    with pytest.raises(ProviderError, match="^web_unavailable$"):
        asyncio.run(collect(provider(lambda _: response)))


def test_split_utf8_heartbeat_and_disconnect_close_the_upstream():
    class Fragments(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            body = json.dumps({"choices": [finish("海风🌊")]}, ensure_ascii=False)
            for chunk in (": keep-alive\r\n\r\ndata: " + body + "\r\n\r\ndata: [DONE]").encode():
                yield bytes([chunk])

        async def aclose(self):
            self.closed = True

    async def cancel(model):
        stream = stream_auto(model, MESSAGES)
        assert await anext(stream) == "海风🌊"
        await stream.aclose()

    for consume in (collect, cancel):
        chunks = Fragments()
        model = provider(lambda _, chunks=chunks: httpx.Response(200, stream=chunks))
        items = asyncio.run(consume(model))
        assert chunks.closed
        if consume == collect:
            assert items == ["海风🌊", {"status": "unused"}]


def test_unterminated_large_line_ends_early_without_forwarding_raw_data(monkeypatch):
    monkeypatch.setattr("emotional_robot.deepseek_web._MAX_STREAM_BYTES", 16)

    class Oversize(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data: " + b"x" * 20
            pytest.fail("reader should stop at the configured size limit")

    with pytest.raises(ProviderError, match="^web_unavailable$"):
        asyncio.run(collect(provider(lambda _: httpx.Response(200, stream=Oversize()))))
