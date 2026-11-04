import asyncio
import json

import httpx
from conftest import conversation, drain, send
from emotional_robot.config import Settings
from emotional_robot.models import Conversation, Message
from emotional_robot.providers import CompatibleProvider
from emotional_robot.summaries import refresh_summary
from sqlalchemy import select


def test_assembled_prompts_remain_isolated_on_a_shared_provider():
    async def handler(request):
        data = json.loads(request.content)
        await asyncio.sleep(0)
        text = data["messages"][0]["content"]
        return httpx.Response(
            200,
            text="data: "
            + json.dumps({"choices": [{"delta": {"content": text}}]})
            + "\n\ndata: [DONE]\n\n",
        )

    provider = CompatibleProvider(
        Settings(_env_file=None, model_api_key="synthetic"), transport=httpx.MockTransport(handler)
    )

    async def consume(name):
        return "".join(
            [
                part
                async for part in provider.stream_messages(
                    [{"role": "system", "content": name}, {"role": "user", "content": "你好"}]
                )
            ]
        )

    async def parallel():
        return await asyncio.gather(consume("甲角色"), consume("乙角色"))

    assert asyncio.run(parallel()) == ["甲角色", "乙角色"]


def test_assembled_stream_can_close_from_a_different_task():
    closed = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
            await asyncio.Event().wait()

        async def aclose(self):
            closed.append(True)

    provider = CompatibleProvider(
        Settings(_env_file=None, model_api_key="synthetic"),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Body())),
    )

    async def close_from_parent():
        stream = provider.stream_messages([{"role": "user", "content": "hello"}])
        assert await asyncio.create_task(anext(stream)) == "hello"
        await stream.aclose()

    asyncio.run(close_from_parent())
    assert closed == [True]


def test_corrected_fact_cannot_reenter_through_another_conversation_summary(system):
    app, client, a, _ = system
    source = conversation(client, a)
    send(client, a, source, "请叫我小周")
    drain(app)
    item = client.get("/v1/memories", headers=a).json()["items"][0]
    second = conversation(client, a)
    send(client, a, second, "我叫什么？")
    with app.state.factory.begin() as session:
        uid = session.scalar(select(Message.user_id).where(Message.conversation_id == second))
        session.add(
            Message(user_id=uid, conversation_id=second, role="user", content="继续谈别的话题")
        )
        session.flush()
        old = refresh_summary(
            session, uid, session.get(Conversation, second), 0, keep_recent=1, trigger_messages=2
        )
        assert old and "小周" in old.content
    result = client.patch(
        "/v1/memories/" + item["id"],
        headers=a,
        json={"revision": item["revision"], "content": "用户希望被称为小林"},
    )
    assert result.status_code == 200
    with app.state.factory.begin() as session:
        summary = refresh_summary(
            session, uid, session.get(Conversation, second), 0, keep_recent=1, trigger_messages=2
        )
        assert summary is None or "小周" not in summary.content


def test_structured_topics_recall_paraphrases_without_fact_words(system):
    _, client, a, b = system
    for text, kind in [("用户目前住在合肥", "fact"), ("用户喜欢拼图", "preference")]:
        client.post("/v1/memories", headers=a, json={"content": text, "kind": kind})
    # Explicit residence metadata, as produced by extraction, not by this query.
    app = system[0]
    from emotional_robot.models import Memory

    with app.state.factory.begin() as session:
        home = session.scalar(select(Memory).where(Memory.content == "用户目前住在合肥"))
        home.predicate = "residence"
    for query, expected in [
        ("我的所在地是什么", "合肥"),
        ("我已经搬到宁波了吗", "合肥"),
        ("你记得我的休闲爱好吗", "拼图"),
    ]:
        rows = client.get("/v1/memories", headers=a, params={"query": query}).json()["items"]
        assert any(expected in row["content"] for row in rows)
        assert client.get("/v1/memories", headers=b, params={"query": query}).json()["items"] == []
