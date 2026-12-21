"""SSE transport for a prepared turn. All database work stays off the event loop."""

import asyncio
import json
import time
from contextlib import aclosing

import anyio
from fastapi.responses import StreamingResponse

from .chat_runs import finish_turn, turn_valid
from .deepseek_web import search, stream_auto
from .model_check import failure_code
from .prompt_builder import with_evidence
from .providers import CompatibleProvider, ProviderError


class ChatStreamingResponse(StreamingResponse):
    def __init__(self, factory, turn, provider):
        self.factory = factory
        self.turn = turn
        self.provider = provider
        self.finished = turn.replay
        self.sources = turn.sources
        self.web_status = None
        self.evidence_cost = 0
        self.sequence = 0
        super().__init__(
            self.events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # A disconnect can cancel send() at any yield, even before the first
            # event. The generator and the run then need independent cleanup.
            with anyio.CancelScope(shield=True):
                try:
                    await self.body_iterator.aclose()
                finally:
                    await self.finish("cancelled")

    async def finish(self, status, content=""):
        if self.finished:
            return False
        with anyio.CancelScope(shield=True):
            committed = await anyio.to_thread.run_sync(
                finish_turn,
                self.factory,
                self.turn,
                status,
                content,
                self.sources,
                self.evidence_cost,
                self.web_status,
            )
            self.finished = True
            return committed

    async def check(self):
        if not await anyio.to_thread.run_sync(turn_valid, self.factory, self.turn):
            raise ProviderError("context_changed")

    def encode(self, event, data):
        self.sequence += 1
        payload = {"request_id": self.turn.run_id, "sequence": self.sequence, **data}
        return (
            f"id: {self.turn.run_id}:{self.sequence}\nevent: {event}\n"
            f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        )

    def upstream(self, messages):
        turn = self.turn
        if turn.options.mode == "auto":
            return stream_auto(self.provider, messages)
        if isinstance(self.provider, CompatibleProvider):
            return self.provider.stream_messages(
                messages, history=turn.history, memories=turn.memories
            )
        return self.provider.stream(turn.history, turn.memories)

    async def events(self):
        turn = self.turn
        try:
            yield self.encode("accepted", {"replayed": turn.replay})
            await self.check()
            if turn.replay:
                if turn.options.web:
                    yield self.encode(
                        "web",
                        {"status": "ready" if self.sources else "unused", "sources": self.sources},
                    )
                    await self.check()
                yield self.encode("token", {"text": turn.saved_content})
                await self.check()
            else:
                output = []
                deadline = turn.deadline
                messages = turn.messages
                if turn.options.mode == "search":
                    yield self.encode("web", {"status": "searching"})
                    await self.check()
                    async with asyncio.timeout(deadline - time.time()):
                        rows = await search(self.provider, turn.options.question)
                    await self.check()
                    if not rows:
                        raise ProviderError("web_empty")
                    messages, self.sources, self.evidence_cost = with_evidence(
                        messages, rows, turn.input_limit
                    )
                    self.web_status = "ready"
                    yield self.encode("web", {"status": "ready", "sources": self.sources})
                    await self.check()
                async with aclosing(self.upstream(messages)) as stream:
                    while True:
                        # Never carry a timeout scope across a yield: ASGI may
                        # close the suspended iterator from a different task.
                        remaining = deadline - time.time()
                        if remaining <= 0:
                            raise TimeoutError
                        async with asyncio.timeout(remaining):
                            token = await anext(stream, None)
                        if token is None:
                            break
                        await self.check()
                        if isinstance(token, dict):
                            self.web_status = token["status"]
                            if self.web_status == "failed":
                                raise ProviderError("web_empty")
                            self.sources = token.get("sources", [])
                            yield self.encode("web", token)
                            continue
                        output.append(token)
                        # For automatic tools, proof of a successful search
                        # arrives in the final chunk. Don't preview unverified
                        # claims if the tool subsequently reports failure.
                        if turn.options.mode != "auto":
                            yield self.encode("token", {"text": token})
                if turn.options.mode == "auto":
                    if self.web_status not in {"ready", "unused"}:
                        raise ProviderError("web_unavailable")
                    await self.check()
                    yield self.encode("token", {"text": "".join(output)})
                if turn.options.inline_sources and self.sources:
                    footer = "\n\n参考来源\n" + "\n".join(
                        f"[{i}] {s['title']}\n{s['url']}" for i, s in enumerate(self.sources, 1)
                    )
                    await self.check()
                    output.append(footer)
                    yield self.encode("token", {"text": footer})
                if not await self.finish("completed", "".join(output)):
                    raise ProviderError("context_changed")
            yield self.encode(
                "completed",
                {
                    "memory_ids": turn.memory_ids,
                    "context_epoch": turn.context_epoch,
                    **({"sources": self.sources} if self.sources else {}),
                },
            )
        except Exception as exc:
            await self.finish("failed")
            code, message = "response_interrupted", "回复中断，请检查连接或刷新记忆后重试。"
            if failure_code(exc) == "insufficient_balance":
                code, message = (
                    "model_balance_insufficient",
                    "模型账户余额不足，请核对余额或更换 API Key。",
                )
            elif turn.options.web and str(exc) != "context_changed":
                if str(exc) == "web_empty":
                    code, message = "web_empty", "没有取得可核实的网页来源，请调整关键词或链接。"
                else:
                    code, message = "web_unavailable", "联网查询或回答未完成，请稍后重试。"
            if turn.options.web:
                yield self.encode("web", {"status": "failed"})
            yield self.encode("error", {"code": code, "message": message})
