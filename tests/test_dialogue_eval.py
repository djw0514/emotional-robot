"""Exercise the real compatible-provider/API path without any network access."""

import asyncio
import gzip
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from emotional_robot.config import Settings

SPEC = importlib.util.spec_from_file_location(
    "evaluate_dialogue", Path(__file__).resolve().parents[1] / "scripts/evaluate_dialogue.py"
)
evaluation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluation)


def question(identity, **checks):
    return {
        "type": "question",
        "id": identity,
        "prompt": "你记得我的称呼是什么？",
        "rubric": "仅依据已确认且未删除的记忆回答；缺少依据时承认不知道。",
        **checks,
    }


def dataset():
    return {
        "version": 1,
        "trajectories": [
            {
                "id": "name",
                "title": "称呼生命周期",
                "steps": [
                    {"type": "chat", "content": "请叫我小满"},
                    question("before", must_not_include=["小满"]),
                    {"type": "confirm_all"},
                    question("confirmed", must_include=["小满"]),
                    {"type": "correct_memory", "match": "小满", "content": "用户希望被称为小禾"},
                    question("corrected", must_include=["小禾"], must_not_include=["小满"]),
                    {"type": "delete_memory", "match": "小禾"},
                    question("deleted", must_not_include=["小禾", "小满"]),
                ],
            }
        ],
    }


def settings(**kwargs):
    return Settings(_env_file=None, model_api_key="fake-evaluation-key", **kwargs)


class Chunks(httpx.SyncByteStream, httpx.AsyncByteStream):
    """Simulate a genuinely chunked body, including split UTF-8 code points."""

    def __init__(self, body):
        self.body = body.encode("utf-8")

    def __iter__(self):
        for offset in range(0, len(self.body), 17):
            yield self.body[offset : offset + 17]

    async def __aiter__(self):
        for chunk in self:
            yield chunk


def model_handler(requests, *, usage=True, duplicate=False):
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.host == "api.deepseek.com"
        assert body["thinking"] == {"type": "disabled"}
        if not body.get("stream"):
            source = body["messages"][-1]["content"]
            facts = [
                {
                    "content": "用户希望被称为小满",
                    "predicate": "preferred_name",
                    "kind": "preference",
                    "evidence": source,
                }
            ]
            if duplicate:
                facts.append(
                    {
                        "content": "用户工作昵称是小满",
                        "predicate": "work_name",
                        "kind": "preference",
                        "evidence": source,
                    }
                )
            response = {"choices": [{"message": {"content": json.dumps({"facts": facts})}}]}
            if usage:
                response["usage"] = {
                    "prompt_tokens": 30,
                    "completion_tokens": 12,
                    "total_tokens": 42,
                }
            return httpx.Response(200, stream=Chunks(json.dumps(response)))
        # Each scored question gets only itself in history. Active retrieved
        # memories are supplied by the API in the production system prompt.
        # PromptBuilder emits separate provenance-labelled JSON blocks. Read
        # only confirmed-memory blocks, never names mentioned in examples,
        # worldbook settings, source excerpts, or the current user question.
        system = body["messages"][0]["content"]
        decoder = json.JSONDecoder()
        memories = []
        for block in system.split("\n\n【memories：参考数据】\n")[1:]:
            memory, _ = decoder.raw_decode(block)
            assert memory["source"] == "confirmed_memory"
            memories.append(memory)
        answer = memories[0]["content"] if memories else "我还不知道你的称呼。"
        stream = "data: " + json.dumps({"choices": [{"delta": {"content": answer}}]}) + "\n\n"
        if usage:
            stream += (
                "data: "
                + json.dumps(
                    {
                        "choices": [],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
                    }
                )
                + "\n\n"
            )
        stream += "data: [DONE]\n\n"
        return httpx.Response(200, stream=Chunks(stream))

    return handler


def test_full_lifecycle_uses_isolated_storage_real_provider_and_cross_session_context(tmp_path):
    requests = []
    configured = settings(
        database_url=f"sqlite:///{tmp_path / 'production.db'}",
        deletion_ledger_path=tmp_path / "production-ledger.sqlite",
    )
    report = evaluation.evaluate(
        dataset(),
        configured,
        work_root=tmp_path / "scratch",
        transport=httpx.MockTransport(model_handler(requests)),
    )
    assert not (tmp_path / "production.db").exists()
    assert not (tmp_path / "production-ledger.sqlite").exists()
    assert list((tmp_path / "scratch").iterdir()) == []
    assert report["summary"]["failed_trajectories"] == 0
    assert report["summary"]["completed_questions"] == 4
    assert report["summary"]["heuristic_passed"] == 4
    assert report["summary"]["model_calls"] == 6  # seed, extract, four questions
    assert report["summary"]["calls_with_usage"] == 6
    assert report["summary"]["human_score"] is None
    assert report["summary"]["cost"] is None
    trajectory = report["trajectories"][0]
    assert trajectory["steps"][0]["memories"][0]["status"] == "candidate"
    assert trajectory["steps"][2]["confirmed_count"] == 1
    assert trajectory["steps"][6]["deletion_job"]["status"] == "completed"
    questions = trajectory["questions"]
    assert len({q["conversation_id"] for q in questions}) == 4
    assert not questions[0]["memory_ids"] and not questions[3]["memory_ids"]
    assert questions[1]["memory_ids"] and questions[2]["memory_ids"]
    for item in questions:
        metric = item["model_metrics"]
        assert 0 <= metric["ttft_ms"] <= metric["total_ms"]
        assert metric["usage"]["total_tokens"] == 60
        assert item["human_review"]["score"] is None
    assert all(len(request["messages"]) == 2 for request in requests)
    assert "fake-evaluation-key" not in json.dumps(report)


def test_missing_upstream_usage_stays_null_and_limit_counts_trajectories(tmp_path):
    cases = dataset()
    cases["trajectories"].append({"id": "second", "steps": [question("unscored")]})
    requests = []
    report = evaluation.evaluate(
        cases,
        settings(),
        limit=1,
        work_root=tmp_path,
        transport=httpx.MockTransport(model_handler(requests, usage=False)),
    )
    assert report["summary"]["trajectories"] == 1
    assert report["summary"]["calls_with_usage"] == 0
    assert all(
        call["usage"] is None and call["cost"] is None
        for call in report["trajectories"][0]["model_calls"]
    )


def test_gzip_extraction_and_stream_usage_are_decoded_without_changing_answers(tmp_path):
    requests = []
    normal = model_handler(requests)

    def handler(request):
        uncompressed = normal(request).read()
        chunks = Chunks("")
        chunks.body = gzip.compress(uncompressed)
        return httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=chunks)

    report = evaluation.evaluate(
        dataset(), settings(), work_root=tmp_path, transport=httpx.MockTransport(handler)
    )
    assert report["summary"]["completed_questions"] == 4
    assert report["summary"]["heuristic_passed"] == 4
    assert report["summary"]["calls_with_usage"] == 6
    calls = report["trajectories"][0]["model_calls"]
    assert next(call for call in calls if call["kind"] == "extract")["usage"]["total_tokens"] == 42
    assert all(call["usage"]["total_tokens"] == 60 for call in calls if call["kind"] == "stream")


def test_usage_observer_does_not_buffer_first_token_until_usage_arrives():
    first_token_seen = False

    class GatedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
            # If the observer pre-reads the full response, this assertion fails.
            assert first_token_seen
            yield b'data: {"choices":[],"usage":{"total_tokens":5}}\n\ndata: [DONE]\n\n'

    provider = evaluation.MeasuredCompatibleProvider(
        settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=GatedStream())),
    )

    async def consume():
        nonlocal first_token_seen
        result = []
        async for token in provider.stream([{"role": "user", "content": "hi"}], []):
            first_token_seen = True
            result.append(token)
        return result

    assert asyncio.run(consume()) == ["first"]
    assert provider.calls[0]["usage"]["total_tokens"] == 5
    assert provider.calls[0]["ttft_ms"] is not None


def test_extraction_observer_preserves_no_retry_after_response_boundary():
    requests = []

    class LateFailure(httpx.SyncByteStream):
        def __iter__(self):
            raise httpx.ConnectError("synthetic failure after headers")
            yield b""  # Make this a generator without delivering any body.

    def handler(request):
        requests.append(request)
        return httpx.Response(200, stream=LateFailure())

    provider = evaluation.MeasuredCompatibleProvider(
        settings(), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(evaluation.ProviderError):
        provider.extract("synthetic source")
    assert len(requests) == 1
    assert provider.calls[0]["cause_type"] == "ConnectError"


def test_configured_retrieval_reuses_one_embedder_with_isolated_users_and_storage(
    tmp_path, monkeypatch
):
    class ToyEmbedder:
        model_id = "shared-evaluation-embedding"
        dimensions = 2

        def documents(self, texts):
            return [[1.0, 0.0] for _ in texts]

        def query(self, text):
            return [1.0, 0.0]

    configured = settings(
        embedding_provider="local",
        embedding_dimensions=2,
        database_url=f"sqlite:///{tmp_path / 'production.db'}",
        deletion_ledger_path=tmp_path / "production-ledger.sqlite",
    )
    builds = []

    def make_shared(passed):
        assert passed is configured
        builds.append(True)
        return ToyEmbedder()

    monkeypatch.setattr(evaluation, "make_embedder", make_shared)
    cases = dataset()
    cases["trajectories"].append(
        {"id": "other-user", "steps": [question("private", must_not_include=["小禾", "小满"])]}
    )
    report = evaluation.evaluate(
        cases,
        configured,
        retrieval="configured",
        work_root=tmp_path / "scratch",
        transport=httpx.MockTransport(model_handler([])),
    )
    assert builds == [True]
    assert report["retrieval"] == "hybrid"
    assert report["embedding_model_id"] == ToyEmbedder.model_id
    assert report["retrieval_mode_counts"] == {"hybrid": 6}
    assert report["summary"]["failed_trajectories"] == 0
    assert report["trajectories"][1]["questions"][0]["memory_ids"] == []
    assert report["trajectories"][1]["questions"][0]["heuristic"]["passed"] is True
    assert configured.embedding_provider == "local"
    assert not (tmp_path / "production.db").exists()
    assert not (tmp_path / "production-ledger.sqlite").exists()


def test_keyword_mode_never_constructs_configured_embedding_provider(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("keyword mode must not initialize or call the configured embedding provider")

    monkeypatch.setattr(evaluation, "make_embedder", forbidden)
    report = evaluation.evaluate(
        dataset(),
        settings(embedding_provider="local"),
        work_root=tmp_path,
        transport=httpx.MockTransport(model_handler([])),
    )
    assert report["retrieval"] == "keyword"
    assert report["embedding_provider"] == "none"
    assert report["embedding_model"] is None


def test_configured_retrieval_reports_actual_fallback_instead_of_claiming_hybrid(
    tmp_path, monkeypatch
):
    class BrokenQuery:
        model_id = "offline-query-embedding"
        dimensions = 2

        def documents(self, texts):
            return [[1.0, 0.0] for _ in texts]

        def query(self, text):
            raise RuntimeError("synthetic unavailable query model")

    monkeypatch.setattr(evaluation, "make_embedder", lambda _: BrokenQuery())
    report = evaluation.evaluate(
        dataset(),
        settings(embedding_provider="local", embedding_dimensions=2),
        retrieval="configured",
        work_root=tmp_path,
        transport=httpx.MockTransport(model_handler([])),
    )
    assert report["retrieval"] == "keyword_fallback"
    assert report["retrieval_mode_counts"] == {"keyword_fallback": 5}
    assert all(
        q["retrieval_mode"] == "keyword_fallback" for q in report["trajectories"][0]["questions"]
    )


def test_ambiguous_memory_match_stops_without_mutating_arbitrary_memory(tmp_path):
    cases = dataset()
    requests = []
    report = evaluation.evaluate(
        cases,
        settings(),
        work_root=tmp_path,
        transport=httpx.MockTransport(model_handler(requests, duplicate=True)),
    )
    row = report["trajectories"][0]
    assert row["error"] == "memory_match_ambiguous"
    assert row["failed_step"] == 4
    assert [q["status"] for q in row["questions"]] == [
        "completed",
        "completed",
        "not_run",
        "not_run",
    ]
    assert report["summary"]["completed_questions"] == 2


def test_failed_upstream_never_becomes_a_passing_question_or_exposes_error_body(tmp_path):
    cases = {
        "version": 1,
        "trajectories": [{"id": "failure", "steps": [question("failed"), question("skipped")]}],
    }
    report = evaluation.evaluate(
        cases,
        settings(),
        work_root=tmp_path,
        transport=httpx.MockTransport(
            lambda _: httpx.Response(429, text="sensitive-upstream-message")
        ),
    )
    assert report["summary"]["failed_trajectories"] == 1
    assert report["summary"]["completed_questions"] == 0
    assert report["summary"]["heuristic_checked"] == 0
    row = report["trajectories"][0]
    assert row["questions"][0]["status"] == "failed"
    assert row["questions"][1]["status"] == "not_run"
    assert row["model_calls"][0]["ttft_ms"] is None
    assert not row["model_calls"][0]["completed"]
    assert row["model_calls"][0]["error_code"] == "model_unavailable"
    assert row["model_calls"][0]["cause_type"] == "HTTPStatusError"
    assert row["model_calls"][0]["http_status"] == 429
    assert "sensitive-upstream-message" not in json.dumps(report)


def test_check_validates_dataset_without_constructing_provider_or_requiring_key(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(dataset()), encoding="utf-8")
    configured = Settings(_env_file=None, model_api_key="")
    monkeypatch.setattr(evaluation, "Settings", lambda: configured)

    def forbidden(*args, **kwargs):
        pytest.fail("--check constructed a provider")

    monkeypatch.setattr(evaluation, "MeasuredCompatibleProvider", forbidden)
    assert evaluation.main(["--check", "--dataset", str(path)]) == 0
    check = json.loads(capsys.readouterr().out)
    assert check["data_valid"] is True
    assert check["configuration"]["api_key_present"] is False
    assert check["configuration"]["ready_to_run"] is False
    assert check["configuration"]["network_called"] is False


def test_keyword_checks_are_optional_and_not_human_scores():
    assert evaluation.keyword_check("我不知道", question("unknown"))["passed"] is None
    checks = question(
        "known", must_include=["Tea"], must_include_any=["乌龙", "绿茶"], must_not_include=["咖啡"]
    )
    assert evaluation.keyword_check("tea 和乌龙", checks)["passed"] is True
    assert evaluation.keyword_check("tea 和咖啡", checks)["passed"] is False


@pytest.mark.parametrize("extraction_failure", [False, True])
def test_missing_candidate_or_extraction_failure_stops_preparation_without_paid_retries(
    tmp_path, extraction_failure
):
    requests = []
    normal = model_handler(requests)

    def handler(request):
        if not json.loads(request.content).get("stream"):
            requests.append(json.loads(request.content))
            if extraction_failure:
                return httpx.Response(503, text="private upstream diagnostic")
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"facts":[]}'}}]})
        return normal(request)

    cases = dataset()
    # Confirm immediately so both failure paths are preparation failures.
    cases["trajectories"][0]["steps"].pop(1)
    report = evaluation.evaluate(
        cases, settings(), work_root=tmp_path, transport=httpx.MockTransport(handler)
    )
    row = report["trajectories"][0]
    assert row["error"] == (
        "worker_task_failed" if extraction_failure else "no_candidates_to_confirm"
    )
    assert len(requests) == 2
    assert all(q["status"] == "not_run" for q in row["questions"])
    assert report["summary"]["heuristic_checked"] == 0
    assert "private upstream diagnostic" not in json.dumps(report)


def test_cli_rejects_output_outside_results_before_any_model_call(tmp_path, monkeypatch, capsys):
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(dataset()), encoding="utf-8")
    monkeypatch.setattr(evaluation, "Settings", settings)

    def forbidden(*args, **kwargs):
        pytest.fail("invalid output path must be rejected before evaluation")

    monkeypatch.setattr(evaluation, "evaluate", forbidden)
    assert (
        evaluation.main(
            ["--run", "--dataset", str(path), "--output", str(tmp_path / "outside.json")]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().out)["error"] == "output_must_be_inside_evals_results"


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d["trajectories"][0]["steps"].append(question("before")),
        lambda d: d["trajectories"][0]["steps"].append({"type": "shell", "content": "ignored"}),
        lambda d: d["trajectories"][0]["steps"][1].update(must_include="not-a-list"),
        lambda d: d["trajectories"][0]["steps"][1].update(new_conversation="false"),
    ],
)
def test_invalid_dataset_is_rejected_before_model_calls(mutation):
    cases = dataset()
    mutation(cases)
    with pytest.raises(evaluation.EvaluationError):
        evaluation.validate_dataset(cases)
