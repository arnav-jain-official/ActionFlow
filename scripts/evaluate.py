# Evaluate ActionFlow against the Langfuse golden dataset and record an experiment.
# Scores are computed server-side by Langfuse code evaluators (scripts/setup_langfuse_evaluators.py),
# so CLI runs, Langfuse UI "via Webhook" runs, and API runs all produce identical single scores.
#   uv run python scripts/evaluate.py       runs all active golden cases in Langfuse
#   uv run python scripts/evaluate.py 8     runs an evenly spaced slice of 8 active cases
import json
import os
import re
import sys
from pathlib import Path

from actionflow import config  # noqa: F401  (loads Langfuse keys from .env)
from actionflow.pipeline import pipeline

DATASET = "actionflow-pipeline"
GOLDEN_FILE = Path(__file__).parents[1] / "data" / "golden_notes.jsonl"
METRICS = [
    "blocked_match",
    "route_match",
    "flags_recall",
    "action_count_match",
    "owner_accuracy",
    "deadline_accuracy",
    "priority_accuracy",
]

TOKEN_RE = re.compile(r"[a-z0-9]+")


def load_cases(limit: int | None) -> list[dict]:
    with open(GOLDEN_FILE, encoding="utf-8") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    if limit and limit < len(rows):
        step = max(1, len(rows) // limit)
        return rows[::step][:limit]
    return rows


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _match_action(expected: dict, candidates: list[dict], used: set[int]) -> int | None:
    """Greedily match an expected action item to the closest extracted item by task token overlap."""
    exp_tokens = set(TOKEN_RE.findall(_norm(expected["task"])))
    best_idx, best_score = None, 0.0
    for idx, cand in enumerate(candidates):
        if idx in used:
            continue
        cand_tokens = set(TOKEN_RE.findall(_norm(cand.get("task", ""))))
        union = exp_tokens | cand_tokens
        overlap = len(exp_tokens & cand_tokens) / len(union) if union else 0.0
        if overlap > best_score:
            best_score = overlap
            best_idx = idx
    return best_idx if best_score >= 0.35 else None


def _deadline_matches(expected: str, got: str) -> bool:
    exp_n, got_n = _norm(expected), _norm(got)
    if exp_n == got_n:
        return True
    if exp_n == "not_available" or got_n == "not_available":
        return False
    return exp_n in got_n or got_n in exp_n


def score_case(row: dict, result: dict) -> dict[str, float]:
    """Offline scoring mirror of the Langfuse code evaluators (used when Langfuse keys are absent)."""
    scores: dict[str, float] = {
        "blocked_match": float(result["blocked"] == row["expected_blocked"]),
        "route_match": float(result["route"] == row["expected_route"]),
    }

    exp_flags = set(row.get("expected_flags", []))
    got_flags = set(result.get("flags", []))
    scores["flags_recall"] = (len(exp_flags & got_flags) / len(exp_flags)) if exp_flags else 1.0

    exp_actions = row.get("expected_actions", [])
    got_actions = result.get("actions", [])
    scores["action_count_match"] = float(len(exp_actions) == len(got_actions))

    if exp_actions and not row["expected_blocked"]:
        used: set[int] = set()
        owner_hits = deadline_hits = priority_hits = 0
        for exp in exp_actions:
            idx = _match_action(exp, got_actions, used)
            if idx is None:
                continue
            used.add(idx)
            cand = got_actions[idx]
            if _norm(cand.get("owner")) == _norm(exp["owner"]):
                owner_hits += 1
            if _deadline_matches(exp["deadline"], cand.get("deadline", "")):
                deadline_hits += 1
            if _norm(cand.get("priority")) == _norm(exp["priority"]):
                priority_hits += 1

        total = len(exp_actions)
        scores["owner_accuracy"] = owner_hits / total
        scores["deadline_accuracy"] = deadline_hits / total
        scores["priority_accuracy"] = priority_hits / total
    else:
        scores["owner_accuracy"] = 1.0
        scores["deadline_accuracy"] = 1.0
        scores["priority_accuracy"] = 1.0

    return scores


def run_experiment(limit: int | None):
    from actionflow.experiment_runner import run_dataset_experiment

    result = run_dataset_experiment(DATASET, limit=limit, max_concurrency=2)
    print(f"\nExperiment: {result.run_name} ({len(result.item_results)} cases)")
    print(f"View results: {result.experiment_url}")


def run_local(limit: int | None):
    """Offline fallback when Langfuse keys are not configured."""
    cases = load_cases(limit)
    totals: dict[str, list[float]] = {metric: [] for metric in METRICS}

    for number, row in enumerate(cases, 1):
        print(f"\n[{number}/{len(cases)}] {row['id']} ({row['category']})")
        try:
            result = pipeline.invoke(
                {"notes": row["notes"]},
                config={"metadata": {"langfuse_tags": ["eval", row["category"]]}},
            )
        except Exception as error:
            print(f"    ERROR: {error}")
            continue

        case_scores = score_case(row, result)
        for metric, value in case_scores.items():
            totals[metric].append(value)
            if value < 1.0:
                print(f"    {metric}: {value:.2f}")

    print("\n" + "=" * 40)
    print("Evaluation Summary")
    print("=" * 40)
    for metric in METRICS:
        values = totals[metric]
        if values:
            print(f"    {metric:20} {sum(values) / len(values):.0%}  (n={len(values)})")


def main():
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    if os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"):
        run_experiment(limit)
    else:
        run_local(limit)
        print("\nLangfuse keys not set — scores printed locally only.")


if __name__ == "__main__":
    main()
