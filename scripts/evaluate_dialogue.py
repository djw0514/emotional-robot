"""Opt-in real-model dialogue evaluation, isolated from the running service.

--check never constructs a provider or sends requests. --run can incur model charges.
Keyword checks are only heuristics; human_review is deliberately left unscored.
"""

import argparse
import json
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from emotional_robot.app import create_app
from emotional_robot.config import Settings
from emotional_robot.embeddings import make_embedder
from emotional_robot.providers import CompatibleProvider, ProviderError
from emotional_robot.security import issue_user
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
DISCLAIMER = "关键词检查仅为启发式信号，不等于人工评分；未填写的人工评分和费用均为 null。"
STEP_TYPES = {
    "chat",
    "confirm_all",
    "new_conversation",
    "question",
    "correct_memory",
    "delete_memory",
}


class EvaluationError(Exception):
    """An intentionally credential-free failure code suitable for saved reports."""


def validate_dataset(dataset):
    if not isinstance(dataset, dict) or dataset.get("version") != 1:
        raise EvaluationError("dataset_version_must_be_1")
    trajectories = dataset.get("trajectories")
    if not isinstance(trajectories, list) or not trajectories:
        raise EvaluationError("dataset_trajectories_required")
    trajectory_ids, question_ids = set(), set()
    for trajectory in trajectories:
        if not isinstance(trajectory, dict):
            raise EvaluationError("invalid_trajectory")
        identity = trajectory.get("id")
        if not isinstance(identity, str) or not identity.strip() or identity in trajectory_ids:
            raise EvaluationError("invalid_or_duplicate_trajectory_id")
        trajectory_ids.add(identity)
        if not isinstance(trajectory.get("steps"), list) or not trajectory["steps"]:
            raise EvaluationError("trajectory_steps_required")
        questions = 0
        for step in trajectory["steps"]:
            if not isinstance(step, dict) or step.get("type") not in STEP_TYPES:
                raise EvaluationError("unsupported_step_type")
            kind = step["type"]
            required = {
                "chat": ("content",),
                "question": ("id", "prompt", "rubric"),
                "correct_memory": ("match", "content"),
                "delete_memory": ("match",),
            }.get(kind, ())
            if any(not isinstance(step.get(key), str) or not step[key].strip() for key in required):
                raise EvaluationError("missing_step_text")
            if len(step.get("content", step.get("prompt", ""))) > (
                2000 if kind == "correct_memory" else 8000
            ):
                raise EvaluationError("step_text_too_long")
            for flag in ("remember", "new_conversation"):
                if flag in step and not isinstance(step[flag], bool):
                    raise EvaluationError("invalid_step_boolean")
            if kind == "question":
                questions += 1
                if step["id"] in question_ids:
                    raise EvaluationError("duplicate_question_id")
                question_ids.add(step["id"])
                for name in ("must_include", "must_include_any", "must_not_include"):
                    values = step.get(name, [])
                    if not isinstance(values, list) or any(
                        not isinstance(v, str) or not v.strip() for v in values
                    ):
                        raise EvaluationError("invalid_keyword_check")
        if not questions:
            raise EvaluationError("trajectory_questions_required")
    return {"trajectories": len(trajectories), "questions": len(question_ids)}


def configuration_status(settings, retrieval="keyword"):
    endpoint = urlparse(settings.model_base_url)
    key_present = bool(settings.model_api_key)
    endpoint_valid = bool(
        endpoint.scheme == "https"
        and endpoint.hostname
        and not endpoint.username
        and not endpoint.password
        and not endpoint.query
        and not endpoint.fragment
    )
    return {
        "configured_provider": settings.provider,
        "evaluation_provider": "compatible",
        "model": settings.model_name,
        "api_key_present": key_present,
        "https_endpoint_valid": endpoint_valid,
        "ready_to_run": key_present
        and endpoint_valid
        and bool(settings.model_name.strip())
        and settings.model_timeout_seconds > 0,
        "retrieval_requested": retrieval,
        "embedding_provider": settings.embedding_provider if retrieval == "configured" else "none",
        "network_called": False,
    }


def keyword_check(answer, step):
    normalized = answer.casefold()
    missing = [word for word in step.get("must_include", []) if word.casefold() not in normalized]
    forbidden = [word for word in step.get("must_not_include", []) if word.casefold() in normalized]
    alternatives = step.get("must_include_any", [])
    any_missing = bool(
        alternatives and not any(word.casefold() in normalized for word in alternatives)
    )
    applicable = any(
        step.get(name) for name in ("must_include", "must_include_any", "must_not_include")
    )
    return {
        "passed": not (missing or forbidden or any_missing) if applicable else None,
        "missing": missing,
        "forbidden": forbidden,
        "any_group_missing": any_missing,
    }


def _numeric_usage(value):
    if not isinstance(value, dict):
        return None
    result = {}
    for key, item in value.items():
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            result[key] = item
        elif isinstance(item, dict):
            nested = _numeric_usage(item)
            if nested:
                result[key] = nested
    return result or None


def _capture_usage(metric, payload):
    try:
        value = json.loads(payload)
    except (ValueError, TypeError):
        return
    usage = _numeric_usage(value.get("usage")) if isinstance(value, dict) else None
    if usage:
        metric["usage"] = usage


def _capture_failure(metric, error):
    cause = error.__cause__
    metric["error_code"] = (
        str(error) if isinstance(error, ProviderError) else "unexpected_provider_error"
    )
    metric["error_type"] = type(error).__name__
    metric["cause_type"] = type(cause).__name__ if cause else None
    status = getattr(getattr(cause, "response", None), "status_code", None)
    metric["http_status"] = status if isinstance(status, int) else None


class MeasuredCompatibleProvider(CompatibleProvider):
    """Production provider with timing/usage observers, not a substitute model.

    The runner executes extraction and generation sequentially, so the current
    record cannot be shared by concurrent requests. TestClient buffers SSE;
    TTFT must therefore be measured inside provider.stream, before that buffer.
    """

    def __init__(self, settings, *, transport=None):
        super().__init__(settings, transport=transport)
        self.calls = []
        self.current = None

    def begin(self, kind):
        self.current = {
            "kind": kind,
            "ttft_ms": None,
            "total_ms": None,
            "usage": None,
            "cost": None,
            "completed": False,
        }
        self.calls.append(self.current)
        return self.current, time.perf_counter()

    def options(self):
        options = super().options()
        metric = self.current

        def observe(response):
            original_read = response.read

            def observed_read():
                # Decode usage only when the provider reads the body. Eagerly
                # reading in this hook would move body failures inside the
                # provider's connection-only retry boundary.
                content = original_read()
                _capture_usage(metric, content)
                return content

            response.read = observed_read
            if response.is_stream_consumed:
                _capture_usage(metric, response.content)

        async def observe_async(response):
            original_lines = response.aiter_lines

            async def observed_lines():
                # Observe the same decoded SSE lines the production provider
                # consumes, without pre-reading or buffering its first token.
                async for line in original_lines():
                    if line.startswith("data:"):
                        _capture_usage(metric, line[5:].strip())
                    yield line

            response.aiter_lines = observed_lines

        options["event_hooks"] = {
            "response": [observe if self.current["kind"] == "extract" else observe_async]
        }
        return options

    def extract(self, text):
        metric, start = self.begin("extract")
        try:
            result = super().extract(text)
            metric["completed"] = True
            return result
        except Exception as error:
            _capture_failure(metric, error)
            raise
        finally:
            metric["total_ms"] = round((time.perf_counter() - start) * 1000, 2)

    async def stream(self, history, memories):
        metric, start = self.begin("stream")
        try:
            async for token in super().stream(history, memories):
                if metric["ttft_ms"] is None:
                    metric["ttft_ms"] = round((time.perf_counter() - start) * 1000, 2)
                yield token
            metric["completed"] = True
        except Exception as error:
            _capture_failure(metric, error)
            raise
        finally:
            metric["total_ms"] = round((time.perf_counter() - start) * 1000, 2)


class DialogueSession:
    def __init__(self, app, client, headers):
        self.app, self.client, self.headers = app, client, headers
        self.conversation_id = None

    def request(self, method, path, **kwargs):
        response = self.client.request(method, path, headers=self.headers, **kwargs)
        if response.status_code >= 400:
            raise EvaluationError(f"api_http_{response.status_code}")
        return response

    def new_conversation(self):
        self.conversation_id = self.request("POST", "/v1/conversations", json={}).json()["id"]

    def drain(self):
        # Stop on the first failed attempt: do not silently spend on model retries.
        for _ in range(100):
            tasks = self.request("GET", "/v1/tasks").json()
            if any(task["status"] == "failed" or task["error_code"] for task in tasks):
                raise EvaluationError("worker_task_failed")
            if all(task["status"] == "completed" for task in tasks):
                return
            if not self.app.state.worker.run_once():
                raise EvaluationError("worker_task_not_ready")
        raise EvaluationError("worker_drain_limit")

    def memories(self, status="all"):
        return self.request("GET", "/v1/memories", params={"status": status, "limit": 200}).json()[
            "items"
        ]

    def matching_memory(self, match):
        rows = [
            row
            for row in self.memories()
            if match in row["content"] and row["status"] in {"active", "candidate"}
        ]
        if len(rows) != 1:
            raise EvaluationError("memory_match_missing" if not rows else "memory_match_ambiguous")
        return rows[0]

    def chat(self, content, remember=False):
        if self.conversation_id is None:
            self.new_conversation()
        start = time.perf_counter()
        response = self.request(
            "POST",
            f"/v1/conversations/{self.conversation_id}/messages",
            json={"content": content, "client_id": uuid4().hex, "remember": remember},
        )
        total_ms = round((time.perf_counter() - start) * 1000, 2)
        event, answer, completed, memory_ids = None, [], False, []
        for line in response.text.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = json.loads(line[5:])
                if event == "error":
                    raise EvaluationError("chat_response_interrupted")
                if event == "token":
                    answer.append(data["text"])
                elif event == "completed":
                    completed, memory_ids = True, data["memory_ids"]
        if not completed or not "".join(answer).strip():
            raise EvaluationError("chat_response_incomplete")
        return {
            "answer": "".join(answer),
            "request_total_ms": total_ms,
            "memory_ids": memory_ids,
            "conversation_id": self.conversation_id,
            "retrieval_mode": self.app.state.evaluation_retrieval_modes[-1],
        }

    def action(self, step):
        kind = step["type"]
        if kind == "new_conversation":
            self.new_conversation()
            return {}
        if kind == "chat":
            result = self.chat(step["content"], step.get("remember", True))
            self.drain()
            return {**result, "memories": self.memories()}
        if kind == "confirm_all":
            candidates = self.memories("candidate")
            if not candidates:
                raise EvaluationError("no_candidates_to_confirm")
            for row in candidates:
                self.request(
                    "PATCH",
                    f"/v1/memories/{row['id']}",
                    json={
                        "revision": row["revision"],
                        "status": "active",
                        "reason": "confirmation",
                    },
                )
            self.drain()
            return {"confirmed_count": len(candidates), "memories": self.memories()}
        row = self.matching_memory(step["match"])
        if kind == "correct_memory":
            corrected = self.request(
                "PATCH",
                f"/v1/memories/{row['id']}",
                json={
                    "revision": row["revision"],
                    "content": step["content"],
                    "reason": "correction",
                },
            ).json()
            self.drain()
            return {"memory": corrected}
        job = self.request("DELETE", f"/v1/memories/{row['id']}").json()
        self.drain()
        job = self.request("GET", f"/v1/deletion-jobs/{job['id']}").json()
        if job["status"] != "completed":
            raise EvaluationError("deletion_not_completed")
        return {"deletion_job": job}


def run_trajectory(
    trajectory, settings, directory, *, transport=None, retrieval="keyword", embedder=None
):
    directory.mkdir(parents=True, exist_ok=True)
    isolated = settings.model_copy(
        update={
            "database_url": "sqlite:///" + str(directory / "eval.db"),
            "deletion_ledger_path": directory / "deletions.sqlite",
            "demo_mode": False,
            "provider": "compatible",
            "auto_worker": False,
            "embedding_provider": settings.embedding_provider
            if retrieval == "configured"
            else "none",
        }
    )
    provider = MeasuredCompatibleProvider(isolated, transport=transport)
    app = create_app(isolated, provider=provider, embedder=embedder)
    retrieval_modes = []
    original_search = app.state.retriever.search

    def observed_search(*args, **kwargs):
        found = original_search(*args, **kwargs)
        retrieval_modes.append(found["mode"])
        return found

    app.state.retriever.search = observed_search
    app.state.evaluation_retrieval_modes = retrieval_modes
    result = {
        "id": trajectory["id"],
        "title": trajectory.get("title"),
        "status": "completed",
        "steps": [],
        "questions": [],
        "model_calls": provider.calls,
        "retrieval_modes": retrieval_modes,
    }
    with TestClient(app) as client:
        with app.state.factory.begin() as database:
            _, token = issue_user(database, "合成对话评测用户")
        session = DialogueSession(app, client, {"Authorization": "Bearer " + token})
        for index, step in enumerate(trajectory["steps"]):
            record = {"index": index, "type": step["type"], "status": "completed"}
            question = None
            if step["type"] == "question":
                question = {
                    "id": step["id"],
                    "prompt": step["prompt"],
                    "rubric": step["rubric"],
                    "human_review": {"score": None, "notes": None},
                    "status": "failed",
                }
                result["questions"].append(question)
            try:
                if question is not None:
                    if step.get("new_conversation", True):
                        session.new_conversation()
                    answer = session.chat(step["prompt"])
                    question.update(
                        answer,
                        status="completed",
                        heuristic=keyword_check(answer["answer"], step),
                        model_metrics=dict(provider.calls[-1]),
                    )
                    record["question_id"] = step["id"]
                else:
                    record.update(session.action(step))
            except Exception as error:
                # Never persist upstream bodies, credentials, URLs or validation input values.
                code = str(error) if isinstance(error, EvaluationError) else type(error).__name__
                record.update(status="failed", error=code)
                result.update(status="failed", error=code, failed_step=index)
                if question is not None:
                    question["error"] = code
                result["steps"].append(record)
                break
            result["steps"].append(record)
    attempted = {question["id"] for question in result["questions"]}
    for step in trajectory["steps"]:
        if step["type"] == "question" and step["id"] not in attempted:
            result["questions"].append(
                {
                    "id": step["id"],
                    "status": "not_run",
                    "rubric": step["rubric"],
                    "human_review": {"score": None, "notes": None},
                }
            )
    return result


def evaluate(dataset, settings, *, limit=None, work_root=None, transport=None, retrieval="keyword"):
    validate_dataset(dataset)
    if retrieval not in {"keyword", "configured"}:
        raise EvaluationError("invalid_retrieval_option")
    if limit is not None and limit < 1:
        raise EvaluationError("limit_must_be_positive")
    if not configuration_status(settings)["ready_to_run"]:
        raise EvaluationError("model_configuration_not_ready")
    private = Path(work_root or ROOT / "data/private")
    private.mkdir(parents=True, exist_ok=True)
    selected = dataset["trajectories"][:limit]
    results = []
    started = time.perf_counter()
    # One cached local model can serve all isolated trajectories. No model is
    # constructed in --check, and keyword mode never invokes embeddings.
    embedder = make_embedder(settings) if retrieval == "configured" else None
    with tempfile.TemporaryDirectory(prefix="dialogue-eval-", dir=private) as directory:
        for index, trajectory in enumerate(selected):
            results.append(
                run_trajectory(
                    trajectory,
                    settings,
                    Path(directory) / str(index),
                    transport=transport,
                    retrieval=retrieval,
                    embedder=embedder,
                )
            )
    questions = [question for trajectory in results for question in trajectory["questions"]]
    scored = [
        question["heuristic"]["passed"]
        for question in questions
        if question.get("heuristic", {}).get("passed") is not None
    ]
    calls = [call for trajectory in results for call in trajectory["model_calls"]]
    modes = [mode for trajectory in results for mode in trajectory["retrieval_modes"]]
    mode_counts = {mode: modes.count(mode) for mode in sorted(set(modes))}
    actual_mode = (
        next(iter(mode_counts)) if len(mode_counts) == 1 else "mixed" if modes else "not_observed"
    )
    return {
        "version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "disclaimer": DISCLAIMER,
        "scope": "synthetic_development",
        "model": settings.model_name,
        "provider": "compatible",
        "transport": "in_process_api",
        "retrieval": actual_mode,
        "retrieval_requested": retrieval,
        "retrieval_mode_counts": mode_counts,
        "embedding_provider": settings.embedding_provider if retrieval == "configured" else "none",
        "embedding_model": settings.embedding_model if embedder else None,
        "embedding_model_id": embedder.model_id if embedder else None,
        "semantic_min_score": settings.semantic_min_score if embedder else None,
        "isolated_database": True,
        "timing_notes": "ttft_ms: provider start to first content token; request_total_ms: buffered API completion. Not phone/network TTFT.",
        "usage_notes": "Only generation/extraction upstream numeric usage fields observed on responses; embedding usage, missing fields and cost remain null. No price estimate.",
        "summary": {
            "trajectories": len(results),
            "failed_trajectories": sum(row["status"] == "failed" for row in results),
            "questions": len(questions),
            "completed_questions": sum(q["status"] == "completed" for q in questions),
            "heuristic_checked": len(scored),
            "heuristic_passed": sum(scored),
            "human_score": None,
            "model_calls": len(calls),
            "calls_with_usage": sum(call["usage"] is not None for call in calls),
            "total_ms": round((time.perf_counter() - started) * 1000, 2),
            "cost": None,
        },
        "trajectories": results,
    }


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="validate data/config without network calls"
    )
    mode.add_argument(
        "--run", action="store_true", help="call the configured real model; may incur charges"
    )
    parser.add_argument("--dataset", type=Path, default=ROOT / "evals/chinese-dialogue.json")
    parser.add_argument("--limit", type=int, help="maximum number of trajectories, not questions")
    parser.add_argument(
        "--retrieval",
        choices=("keyword", "configured"),
        default="keyword",
        help="keyword baseline, or use the configured embedding provider/model",
    )
    parser.add_argument("--output", type=Path, default=ROOT / "evals/results/chinese-dialogue.json")
    args = parser.parse_args(argv)
    try:
        dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
        counts = validate_dataset(dataset)
        if args.limit is not None and args.limit < 1:
            raise EvaluationError("limit_must_be_positive")
        settings = Settings()
        if args.check:
            print(
                json.dumps(
                    {
                        "data_valid": True,
                        **counts,
                        "configuration": configuration_status(settings, args.retrieval),
                        "disclaimer": DISCLAIMER,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        output = args.output.resolve()
        if not output.is_relative_to((ROOT / "evals/results").resolve()):
            raise EvaluationError("output_must_be_inside_evals_results")
        report = evaluate(dataset, settings, limit=args.limit, retrieval=args.retrieval)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {"output": str(output), **report["summary"], "disclaimer": DISCLAIMER},
                ensure_ascii=False,
            )
        )
        return 1 if report["summary"]["failed_trajectories"] else 0
    except Exception as error:
        code = str(error) if isinstance(error, EvaluationError) else type(error).__name__
        print(json.dumps({"error": code}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
