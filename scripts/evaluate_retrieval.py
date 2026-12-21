"""Compare keyword and actual local Chinese embedding retrieval on fixed synthetic data."""

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from emotional_robot.app import create_app
from emotional_robot.config import Settings
from emotional_robot.memory import recall, usable_memories
from emotional_robot.models import MemoryEmbedding
from emotional_robot.security import issue_user
from fastapi.testclient import TestClient
from sqlalchemy import select

LIMIT = 5


def prepare_memories(app, client, user_id, memories):
    embedder = app.state.retriever.embedder
    if embedder is None:
        raise RuntimeError("The retrieval comparison requires a local embedding model")
    ids, characters = {}, set()
    for memory in memories:
        response = client.post("/v1/memories", json={"content": memory["content"]})
        response.raise_for_status()
        item = response.json()
        ids[memory["id"]] = item["id"]
        characters.add(item["character_id"])
    # The API resolves the legacy companion alias before storing each record.
    # Lower-level keyword retrieval matches the persisted character ID exactly.
    if len(characters) != 1:
        raise RuntimeError("Expected one character for the evaluation corpus")
    character_id = characters.pop()
    for _ in memories:
        if not app.state.worker.run_once():
            break
    with app.state.factory() as session:
        active = {m.id: m.revision for m in usable_memories(session, user_id, character_id)}
        if len(active) != len(memories) or set(active) != set(ids.values()):
            raise RuntimeError("Active candidate IDs differ from the evaluation corpus")
        indexed = dict(
            session.execute(
                select(MemoryEmbedding.memory_id, MemoryEmbedding.revision).where(
                    MemoryEmbedding.memory_id.in_(active),
                    MemoryEmbedding.model_id == embedder.model_id,
                    MemoryEmbedding.dimensions == embedder.dimensions,
                )
            ).all()
        )
        if indexed != active:
            raise RuntimeError("Incomplete local index. Run robot prepare-model first")
    return character_id, ids


def evaluate(app, memories):
    if not memories or len({m["id"] for m in memories}) != len(memories):
        raise ValueError("Expected nonempty memories with unique IDs")
    if any(not m["queries"] or not all(q.strip() for q in m["queries"]) for m in memories):
        raise ValueError("Every memory needs nonempty queries")
    settings = app.state.settings
    results, durations = [], []
    with app.state.factory.begin() as session:
        user, token = issue_user(session, "合成评测用户")
        user_id = user.id
    with TestClient(app, headers={"Authorization": "Bearer " + token}) as client:
        character_id, ids = prepare_memories(app, client, user_id, memories)
        candidates = set(ids.values())
        for memory in memories:
            expected = ids[memory["id"]]
            for query in memory["queries"]:
                with app.state.factory() as session:
                    lexical = recall(session, user_id, character_id, query, LIMIT)
                params = {"character_id": character_id, "query": query, "limit": LIMIT}
                start = time.perf_counter()
                response = client.get("/v1/memories", params=params)
                response.raise_for_status()
                data = response.json()
                mode = data["mode"]
                if mode not in ("hybrid", "keyword_fallback"):
                    raise RuntimeError(f"Unexpected retrieval mode {mode}")
                hybrid = mode == "hybrid"
                if hybrid:
                    durations.append((time.perf_counter() - start) * 1000)
                lexical_ids = [x["id"] for x in lexical]
                returned_ids = [x["id"] for x in data["items"]]
                if not candidates.issuperset(lexical_ids + returned_ids):
                    raise RuntimeError("Retrieved a memory outside the evaluation corpus")
                results.append(
                    {
                        "case_id": memory["id"],
                        "query": query,
                        "mode": mode,
                        "keyword_count": len(lexical_ids),
                        "keyword_top1": expected in lexical_ids[:1],
                        "keyword_recall5": expected in lexical_ids,
                        "hybrid_count": len(returned_ids) if hybrid else None,
                        "hybrid_top1": expected in returned_ids[:1] if hybrid else None,
                        "hybrid_recall5": expected in returned_ids if hybrid else None,
                    }
                )
    paired = [row for row in results if row["mode"] == "hybrid"]
    summary = {
        "questions": len(results),
        "paired_questions": len(paired),
        "keyword_fallback": len(results) - len(paired),
        "keyword_empty": sum(row["keyword_count"] == 0 for row in paired),
        "hybrid_empty": sum(row["hybrid_count"] == 0 for row in paired),
        "memories": len(memories),
        "model": settings.embedding_model,
        "model_id": app.state.retriever.model_id,
        "dimensions": settings.embedding_dimensions,
        "threshold": settings.semantic_min_score,
        "p50_ms": round(statistics.median(durations), 2) if durations else None,
        "p95_ms": round(sorted(durations)[int(0.95 * (len(durations) - 1))], 2)
        if durations
        else None,
        **{
            key: round(sum(row[key] for row in paired) / len(paired), 4) if paired else None
            for key in ("keyword_top1", "keyword_recall5", "hybrid_top1", "hybrid_recall5")
        },
    }
    return {"summary": summary, "results": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="evals/results/chinese-retrieval.json")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    cases = json.loads((root / "evals/chinese-retrieval.json").read_text(encoding="utf-8"))
    private = root / "data/private"
    private.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="retrieval-eval-", dir=private) as directory:
        settings = Settings(
            database_url="sqlite:///" + str(Path(directory) / "eval.db"),
            demo_mode=False,
            provider="demo",
            auto_worker=False,
            embedding_provider="local",
            embedding_cache_dir=root / "data/private/models",
            deletion_ledger_path=Path(directory) / "deletions.sqlite",
        )
        report = evaluate(create_app(settings), cases["memories"])
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(report["summary"], ensure_ascii=False))
        return 1 if report["summary"]["keyword_fallback"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
