"""A small live probe that never opens the application database or prints credentials."""

import asyncio
import time

import httpx

from .config import Settings
from .providers import CompatibleProvider


def failure_code(exc: Exception) -> str:
    current = exc
    while current is not None:
        if isinstance(current, httpx.HTTPStatusError):
            status = current.response.status_code
            return {
                400: "invalid_request_or_model",
                401: "invalid_api_key",
                402: "insufficient_balance",
                403: "access_denied",
                404: "model_or_endpoint_not_found",
                429: "rate_limited",
            }.get(status, "upstream_server_error" if status >= 500 else "upstream_http_error")
        if isinstance(current, httpx.TimeoutException):
            return "timeout"
        if isinstance(current, httpx.ConnectError):
            return "connection_failed"
        current = current.__cause__
    return "invalid_model_response"


async def check_model(settings: Settings, *, transport=None) -> dict:
    result = {
        "ok": False,
        "model": settings.model_name,
        "key_configured": bool(settings.model_api_key.get_secret_value().strip()),
        "stream_ok": False,
        "extraction_ok": False,
        "first_token_seconds": None,
        "total_seconds": None,
    }
    if not result["key_configured"]:
        return {**result, "error": "missing_api_key"}
    try:
        provider = CompatibleProvider(settings, transport=transport)
    except ValueError:
        return {**result, "error": "invalid_configuration"}
    started = time.perf_counter()
    try:
        async for _ in provider.stream(
            [{"role": "user", "content": "这是连接测试，请只回复：你好。"}], []
        ):
            if result["first_token_seconds"] is None:
                result["first_token_seconds"] = round(time.perf_counter() - started, 3)
        result["stream_ok"] = True
        facts = await asyncio.to_thread(provider.extract, "请叫我小岚。")
        result["extraction_ok"] = any(
            fact.predicate == "preferred_name" and "小岚" in fact.content for fact in facts
        )
        result["ok"] = result["extraction_ok"]
        if not result["ok"]:
            result["error"] = "extraction_check_failed"
    except Exception as exc:
        result["error"] = failure_code(exc)
    result["total_seconds"] = round(time.perf_counter() - started, 3)
    return result
