"""Opt-in DeepSeek Search and Chat Completions server tools.

Only the official API origin receives requests. A result URL is untrusted
display metadata and is never fetched by the application server.
"""

import asyncio
import json
import re
import unicodedata
from collections.abc import AsyncIterator
from urllib.parse import unquote, urlsplit

import httpx

from .config import Settings
from .providers import CompatibleProvider, ProviderError

MAX_QUERY_CHARS = 512
_MAX_SOURCES = 5
_MAX_SEARCH_BYTES = 256 * 1024
_MAX_STREAM_BYTES = 4 * 1024 * 1024
_ORIGIN = "https://api.deepseek.com"
_URL = re.compile(r"""https?://[^\s<>"'，。？！；、【】“”‘’《》（）]*""", re.I)
# Best-effort guard for accidental pastes. It is not a general PII detector.
_SECRET = re.compile(
    r"(?i)(?:\bBearer\s+\S{8,}|(?<![A-Za-z0-9_-])(?:sk-|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{12,}"
    r"|(?:password|passwd|api[_-]?key|secret|authorization|token|密码|密钥|口令)\s*[:=：是为]\s*\S"
    r"|(?:手机号|身份证号|银行卡号)\s*[码]?\s*[:=：是为]?\s*\d{6,}"
    r"|-----BEGIN [\w ]*PRIVATE KEY-----)"
)
_SIGNED = re.compile(
    r"(?i)[?&#;](?:[\w.-]*(?:token|signature|credential|password|secret|api[_-]?key|sessionid)"
    r"|key|sig|auth|code|session|jwt|ticket|sid|access[_-]?key|sso|oauth)=(?=.)"
)
_PRIVATE_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".corp",
    ".lan",
    ".home",
    ".arpa",
    ".onion",
)


def supports_web(settings: Settings) -> bool:
    # Never use the credentials of a custom OpenAI-compatible endpoint here.
    return (
        settings.web_search_enabled
        and settings.model_name == "deepseek-flash"
        and settings.model_base_url in {_ORIGIN, _ORIGIN + "/", _ORIGIN + "/v1", _ORIGIN + "/v1/"}
    )


def _safe_url(url: str) -> bool:
    if (
        not url
        or len(url) > 1024
        or any(
            c.isspace() or c in "\\<>\"'" or unicodedata.category(c).startswith("C") for c in url
        )
    ):
        return False
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.port not in (None, 443)
        ):
            return False
    except ValueError:
        return False
    # Syntactic check only, without any DNS lookups. A letter in the final
    # label also rules out alternate numeric forms such as 127.1.
    labels = host.split(".")
    if (
        len(labels) < 2
        or len(host) > 253
        or host.endswith(_PRIVATE_SUFFIXES)
        or not re.fullmatch("[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", v) for v in labels)
    ):
        return False
    decoded = unquote(unquote(url))
    return not (
        _SECRET.search(decoded) or _SIGNED.search(decoded) or "\n" in decoded or "\r" in decoded
    )


def validate_web_input(text: str) -> None:
    if _SECRET.search(text) or any(
        not _safe_url(match[0].rstrip(".,;:!?)]}")) for match in _URL.finditer(text)
    ):
        raise ValueError("invalid_web_query")


def validate_query(query: str) -> str:
    query = query.strip()
    if not 1 <= len(query) <= MAX_QUERY_CHARS:
        raise ValueError("invalid_web_query")
    validate_web_input(query)
    return query


def _clean(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    # Strip controls, bidi overrides and invisible separators from untrusted labels.
    words = "".join(" " if unicodedata.category(c).startswith("C") else c for c in value)
    return " ".join(words.split())[:limit]


def _source(row: object) -> dict | None:
    if not isinstance(row, dict):
        return None
    url = row.get("url")
    if not isinstance(url, str) or not _safe_url(url):
        return None
    title = _clean(row.get("title"), 120)
    try:
        validate_web_input(title)
    except ValueError:
        title = ""
    return {"url": url, "title": title or urlsplit(url).hostname}


async def search(provider: CompatibleProvider, query: str) -> list[dict]:
    """One independently billed request. No transcript, account info or automatic retry."""
    if not supports_web(provider.settings):
        raise ProviderError("web_unavailable")
    data = {"query": validate_query(query), "count": _MAX_SOURCES, "need_content": False}
    try:
        async with asyncio.timeout(10), httpx.AsyncClient(**provider.options()) as client:
            async with client.stream("POST", _ORIGIN + "/v1/tools/search", json=data) as response:
                response.raise_for_status()
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(raw) + len(chunk) > _MAX_SEARCH_BYTES:
                        raise ValueError
                    raw.extend(chunk)
        body = json.loads(raw)
        if (
            not isinstance(body, dict)
            or body.get("error")
            or not isinstance(body.get("results"), list)
        ):
            raise ValueError
        results = {}
        for row in body["results"]:
            source = _source(row)
            if source is None or source["url"] in results:
                continue
            snippet = _clean(row.get("snippet"), 320) or _clean(row.get("summary"), 320)
            if not snippet:
                continue
            try:
                validate_web_input(snippet)
            except ValueError:
                continue
            results[source["url"]] = {**source, "snippet": snippet}
            if len(results) >= _MAX_SOURCES:
                break
        return list(results.values())
    except httpx.HTTPStatusError as exc:
        # Preserve the HTTP status for the existing balance error mapper.
        raise ProviderError("web_unavailable") from exc
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        raise ProviderError("web_unavailable") from None


class _ToolResults:
    """Collect only display-safe evidence from completed server-side calls."""

    def __init__(self):
        self.used = False
        self.sources: dict[str, dict] = {}

    def record(self, call: dict) -> None:
        self.used = True
        if call.get("status") != "completed" or call.get("error"):
            return
        rows = call.get("sources") or []
        if not isinstance(rows, list):
            raise ValueError
        for row in [*rows, call.get("page")]:
            if source := _source(row):
                self.sources[source["url"]] = source

    def progress(self, event: dict) -> dict | None:
        kind = event.get("type")
        if kind == "call_completed":
            self.record(event["call"])
        elif kind == "call_started":
            self.used = True
            action = event["call"]["action"]["type"]
            return {"status": "searching" if action == "search" else "reading"}
        return None

    def final(self, delta: dict) -> dict:
        for step in delta.get("server_tool_calls") or []:
            for call in step["calls"]:
                self.record(call)
        ordered = {}
        for annotation in delta.get("annotations") or []:
            if annotation.get("type") == "url_citation":
                self.used = True
                url = annotation["url_citation"]["url"]
                if url in self.sources:
                    ordered[url] = self.sources[url]
        # If the model cited sources, show those only. Otherwise show the
        # successful results, never an unverified link supplied in prose.
        if self.sources:
            return {
                "status": "ready",
                "sources": list((ordered or self.sources).values())[:_MAX_SOURCES],
            }
        return {"status": "failed" if self.used else "unused"}


async def _data_lines(response: httpx.Response) -> AsyncIterator[str]:
    # Bound data before buffering a whole line: a final tool event may contain
    # a large encrypted signature. Decode only after a complete UTF-8 line.
    size = 0
    pending = bytearray()
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > _MAX_STREAM_BYTES:
            raise ValueError
        for index, piece in enumerate(chunk.split(b"\n")):
            if index:
                if pending.startswith(b"data:"):
                    yield pending[5:].decode("utf-8").strip()
                pending.clear()
            pending.extend(piece)
    if pending.startswith(b"data:"):
        yield pending[5:].decode("utf-8").strip()


async def stream_auto(
    provider: CompatibleProvider, messages: list[dict]
) -> AsyncIterator[str | dict]:
    """Yield ordinary text and normalized web status. Never forward raw tool events."""
    if not supports_web(provider.settings):
        raise ProviderError("web_unavailable")
    question = messages[-1]["content"]
    validate_web_input(question)
    tools = [{"type": "deepseek_web_search"}]
    if _URL.search(question):
        tools.append({"type": "deepseek_read_url"})
    body = provider.payload(
        messages,
        stream=True,
        stream_options={"include_usage": True},
        max_tokens=1500,
        tools=tools,
    )
    results = _ToolResults()
    final = None
    text_seen = False
    try:
        async with httpx.AsyncClient(**provider.options()) as client:
            async with client.stream("POST", "chat/completions", json=body) as response:
                response.raise_for_status()
                async for data in _data_lines(response):
                    if not data:
                        continue
                    if data == "[DONE]":
                        if final is None or not text_seen:
                            raise ValueError
                        yield final
                        return
                    chunk = json.loads(data)
                    if chunk.get("error"):
                        raise ValueError
                    choices = chunk["choices"]
                    if choices == [] and "usage" in chunk:
                        continue
                    if final is not None or not isinstance(choices, list) or len(choices) != 1:
                        raise ValueError
                    choice = choices[0]
                    if event := choice.get("server_tool_event"):
                        if progress := results.progress(event):
                            yield progress
                    delta = choice.get("delta") or {}
                    content = delta.get("content")
                    if content:
                        if not isinstance(content, str):
                            raise ValueError
                        text_seen |= bool(content.strip())
                        yield content
                    if choice.get("finish_reason") is not None:
                        if choice["finish_reason"] != "stop":
                            raise ValueError
                        final = results.final(delta)
        raise ProviderError("web_unavailable")
    except httpx.HTTPStatusError as exc:
        raise ProviderError("web_unavailable") from exc
    except (
        httpx.HTTPError,
        TimeoutError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
    ):
        raise ProviderError("web_unavailable") from None
