# Upload golden_notes.jsonl to a Langfuse dataset for experiments & evaluation
#   uv run python scripts/upload_dataset.py       uploads all cases
#   uv run python scripts/upload_dataset.py 10    uploads a stratified sample of 10
import json
import random
import sys
from pathlib import Path

from langfuse import get_client

from actionflow import config  # noqa: F401  (loads Langfuse keys from .env)

DATASET = "actionflow-golden"
GROUP_BY = "category"
GOLDEN_FILE = Path(__file__).parents[1] / "data" / "golden_notes.jsonl"


def stratified_sample(rows: list[dict], size: int) -> list[tuple[int, dict]]:
    if size >= len(rows):
        return list(enumerate(rows, 1))

    groups: dict[str, list[tuple[int, dict]]] = {}
    for number, row in enumerate(rows, 1):
        groups.setdefault(row[GROUP_BY], []).append((number, row))

    shares = {name: size * len(group) / len(rows) for name, group in groups.items()}
    counts = {name: int(share) for name, share in shares.items()}

    # Assign remaining slots to the groups with the largest fractional shares
    by_fraction = sorted(shares, key=lambda name: shares[name] - counts[name], reverse=True)
    for name in by_fraction[: size - sum(counts.values())]:
        counts[name] += 1

    picker = random.Random(42)  # fixed seed for reproducible samples
    return [item for name, group in groups.items() for item in picker.sample(group, counts[name])]


def main():
    with open(GOLDEN_FILE, encoding="utf-8") as file:
        rows = [json.loads(line) for line in file if line.strip()]

    size = int(sys.argv[1]) if len(sys.argv) > 1 else len(rows)
    sample = stratified_sample(rows, size)

    langfuse = get_client()
    langfuse.create_dataset(
        name=DATASET,
        description="Golden meeting notes dataset covering extraction, corrections, priorities, and guardrails.",
    )

    for number, row in sample:
        langfuse.create_dataset_item(
            dataset_name=DATASET,
            id=f"{DATASET}-{row['id']}",  # deterministic id so reruns update instead of duplicating
            input={"notes": row["notes"]},
            expected_output={
                "actions": row["expected_actions"],
                "expected_blocked": row["expected_blocked"],
                "expected_route": row["expected_route"],
                "expected_flags": row["expected_flags"],
            },
            metadata={"category": row["category"], "line": number},
        )
        print(f"{row['category']:20} {row['notes'].splitlines()[0][:55]}")

    langfuse.flush()
    print(f"\nUploaded {len(sample)} cases to Langfuse dataset '{DATASET}'")


if __name__ == "__main__":
    main()
