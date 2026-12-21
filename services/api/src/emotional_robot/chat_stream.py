"""SSE transport for a prepared turn. All database work stays off the event loop."""

import asyncio
import json
import time
from contextlib import aclosing

import anyio
from fastapi.responses import StreamingResponse

from .chat_runs import finish_turn, turn_valid
from .model_check import failure_code
from .providers import CompatibleProvider, ProviderError


class ChatStreamingResponse(StreamingResponse):
    def __init__(self, factory, turn, provider):
        self.factory = factory
        self.turn = turn
        self.provider = provider
        self.finished = turn.replay
        self.sequence = 0
        super().__init__(
            self.events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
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
                finish_turn, self.factory, self.turn, status, content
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

    def upstream(self):
        turn = self.turn
        if isinstance(self.provider, CompatibleProvider):
            return self.provider.stream_messages(
                turn.messages, history=turn.history, memories=turn.memories
            )
        return self.provider.stream(turn.history, turn.memories)

    async def events(self):
        turn = self.turn
        try:
            yield self.encode("accepted", {"replayed": turn.replay})
            await self.check()
            if turn.replay:
                yield self.encode("token", {"text": turn.saved_content})
                await self.check()
            else:
                output = []
                deadline = turn.deadline
                async with aclosing(self.upstream()) as stream:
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
                        output.append(token)
                        yield self.encode("token", {"text": token})
                if not await self.finish("completed", "".join(output)):
                    raise ProviderError("context_changed")
            yield self.encode(
                "completed", {"memory_ids": turn.memory_ids, "context_epoch": turn.context_epoch}
            )
        except Exception as exc:
            await self.finish("failed")
            balance_error = failure_code(exc) == "insufficient_balance"
            yield self.encode(
                "error",
                {
                    "code": "model_balance_insufficient"
                    if balance_error
                    else "response_interrupted",
                    "message": "模型账户余额不足，请核对余额或更换 API Key。"
                    if balance_error
                    else "回复中断，请检查连接或刷新记忆后重试。",
                },
            )
