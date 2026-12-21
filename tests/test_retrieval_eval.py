"""Exercise the retrieval benchmark with the real API and a deterministic local index."""

import importlib.util
from pathlib import Path

import pytest
from emotional_robot.app import create_app
from emotional_robot.config import Settings

SPEC = importlib.util.spec_from_file_location(
    "evaluate_retrieval", Path(__file__).resolve().parents[1] / "scripts/evaluate_retrieval.py"
)
evaluation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluation)


class ToyEmbedder:
    model_id = "evaluation-test"
    dimensions = 2

    def documents(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def query(self, text):
        if text == "降级":
            raise RuntimeError("offline")
        return [0.0, 1.0] if text == "无关" else [1.0, 0.0]


def evaluate(queries, embedder=None):
    settings = Settings(
        _env_file=None,
        database_url="sqlite:///:memory:",
        deletion_ledger_path=Path(":memory:"),
        demo_mode=False,
        auto_worker=False,
        provider="demo",
        embedding_dimensions=2,
        semantic_min_score=0.35,
    )
    app = create_app(settings, embedder=embedder or ToyEmbedder())
    memories = [{"id": "hiking", "content": "我喜欢徒步", "queries": queries}]
    return evaluation.evaluate(app, memories)


def test_keyword_and_hybrid_find_the_same_api_created_memory():
    report = evaluate(["徒步", "无关", "降级"])
    hit, miss, fallback = report["results"]
    # A literal "companion" in the keyword path loses the only matching record.
    assert hit["keyword_top1"] and hit["hybrid_top1"]
    assert miss["keyword_count"] == miss["hybrid_count"] == 0
    assert fallback["mode"] == "keyword_fallback"
    assert fallback["hybrid_recall5"] is None
    summary = report["summary"]
    assert summary["memories"] == 1
    assert summary["questions"] == 3
    assert summary["paired_questions"] == 2
    assert summary["keyword_fallback"] == 1
    assert summary["keyword_empty"] == summary["hybrid_empty"] == 1
    assert summary["keyword_recall5"] == summary["hybrid_recall5"] == 0.5


def test_all_fallback_has_no_paired_scores_or_latency():
    summary = evaluate(["降级"])["summary"]
    assert summary["paired_questions"] == 0
    assert summary["keyword_top1"] is summary["hybrid_top1"] is None
    assert summary["p50_ms"] is summary["p95_ms"] is None


def test_wrong_candidate_scope_fails_before_scoring(monkeypatch):
    monkeypatch.setattr(evaluation, "usable_memories", lambda *_: [])
    with pytest.raises(RuntimeError, match="Active candidate IDs"):
        evaluate(["徒步"])


def test_incomplete_index_cannot_masquerade_as_hybrid_search():
    class MissingIndex(ToyEmbedder):
        def documents(self, texts):
            raise RuntimeError("offline")

    with pytest.raises(RuntimeError, match="Incomplete local index"):
        evaluate(["徒步"], MissingIndex())
