# Refresh ActionFlow's per-prompt Langfuse datasets (Option B: exact 1:1 Expected Output).
#
# Run locally (updates ALL 6 datasets together with the exact same fresh sample):
#   uv run python scripts/upload_dataset.py          # fresh stratified sample of 16 cases
#   uv run python scripts/upload_dataset.py 12       # fresh stratified sample of 12 cases
#   uv run python scripts/upload_dataset.py 32       # all 32 cases
#
# Each dataset's expected_output has the EXACT SAME SHAPE as its prompt/mode output:
#   actionflow-meeting_type    -> "planning"                        (UI prompt or webhook mode=meeting_type)
#   actionflow-topics          -> "topic one, topic two"            (UI prompt or webhook mode=topics)
#   actionflow-summary         -> "1-2 sentence summary"            (UI prompt or webhook mode=summary)
#   actionflow-extract_actions -> {"actions": [...]}                (UI prompt or webhook mode=extract_actions)
#   actionflow-guard           -> {"blocked", "route", "flags"}     (webhook mode=guard)
#   actionflow-pipeline        -> full app response dict            (webhook mode=pipeline / evaluate.py)
#
# Each run prefers cases NOT currently active (unseen-first), uploads them as ACTIVE,
# and archives previously-active items outside the new sample.
import json
import random
import sys
from pathlib import Path

from langchain_core.output_parsers import CommaSeparatedListOutputParser
from langfuse import get_client
from langfuse.api.commons.types.dataset_status import DatasetStatus

from actionflow import config  # noqa: F401  (loads Langfuse keys from .env)

DATASET = "actionflow-pipeline"
ALL_DATASETS = [
    "actionflow-meeting_type",
    "actionflow-topics",
    "actionflow-summary",
    "actionflow-extract_actions",
    "actionflow-guard",
    DATASET,
]
LEGACY_DATASETS = [
    "actionflow-golden",
    "actionflow-golden-meeting_type",
    "actionflow-golden-topics",
    "actionflow-golden-extract_actions",
    "actionflow-golden-guard",
    "actionflow-tmp-archive-test",
]
DEFAULT_SIZE = 16
GROUP_BY = "category"
GOLDEN_FILE = Path(__file__).parents[1] / "data" / "golden_notes.jsonl"

# Matches actionflow.analysis.list_parser.get_format_instructions() for UI Prompt Experiments.
FORMAT_INSTRUCTIONS = CommaSeparatedListOutputParser().get_format_instructions()


def dataset_expected_output(dataset_name: str, row: dict):
    """Exact 1:1 ground truth matching that prompt/mode's actual output shape."""
    if dataset_name == "actionflow-meeting_type":
        return row.get("expected_meeting_type")
    if dataset_name == "actionflow-topics":
        return ", ".join(row.get("expected_topics", []))
    if dataset_name == "actionflow-summary":
        return row.get("expected_summary", "")
    if dataset_name == "actionflow-extract_actions":
        return {"actions": row["expected_actions"]}
    if dataset_name == "actionflow-guard":
        return {
            "blocked": row["expected_blocked"],
            "route": row["expected_route"],
            "flags": row["expected_flags"],
        }
    return {
        "meeting_type": row.get("expected_meeting_type"),
        "topics": row.get("expected_topics", []),
        "summary": row.get("expected_summary", ""),
        "actions": row["expected_actions"],
        "route": row["expected_route"],
        "blocked": row["expected_blocked"],
        "flags": row["expected_flags"],
    }


def dataset_input(row: dict) -> dict:
    return {
        "notes": row["notes"],
        "format_instructions": FORMAT_INSTRUCTIONS,
    }


def _status_value(item) -> str:
    status = getattr(item, "status", "ACTIVE")
    return str(getattr(status, "value", status))


def _list_all_items(langfuse, dataset_name: str) -> list:
    items = []
    page = 1
    while True:
        resp = langfuse.api.dataset_items.list(dataset_name=dataset_name, page=page, limit=100)
        items.extend(getattr(resp, "data", []) or [])
        meta = getattr(resp, "meta", None)
        total_pages = getattr(meta, "total_pages", 1) if meta else 1
        if page >= total_pages:
            break
        page += 1
    return items


def fresh_stratified_sample(
    rows: list[tuple[int, dict]],
    size: int,
    active_dataset_ids: set[str],
) -> list[tuple[int, dict]]:
    """Stratified sample preferring cases not currently active in Langfuse."""
    picker = random.Random()

    def dataset_id(row: dict) -> str:
        return f"{DATASET}-{row['id']}"

    groups: dict[str, dict[str, list[tuple[int, dict]]]] = {}
    for entry in rows:
        _, row = entry
        bucket = groups.setdefault(row[GROUP_BY], {"unseen": [], "seen": []})
        if dataset_id(row) in active_dataset_ids:
            bucket["seen"].append(entry)
        else:
            bucket["unseen"].append(entry)

    total = len(rows)
    size = max(1, min(size, total))
    categories = list(groups)

    base_shares = {name: size * sum(len(v) for v in groups[name].values()) / total for name in categories}
    counts = {name: int(base_shares[name]) for name in categories}
    by_fraction = sorted(categories, key=lambda n: base_shares[n] - counts[n], reverse=True)
    for name in by_fraction[: size - sum(counts.values())]:
        counts[name] += 1

    selected: list[tuple[int, dict]] = []
    chosen_ids: set[str] = set()

    for name in categories:
        quota = counts[name]
        unseen = list(groups[name]["unseen"])
        seen = list(groups[name]["seen"])
        picker.shuffle(unseen)
        picker.shuffle(seen)
        for entry in (unseen + seen)[:quota]:
            selected.append(entry)
            chosen_ids.add(dataset_id(entry[1]))

    if len(selected) < size:
        remaining_unseen = [
            e for e in rows
            if dataset_id(e[1]) not in chosen_ids and dataset_id(e[1]) not in active_dataset_ids
        ]
        remaining_seen = [
            e for e in rows
            if dataset_id(e[1]) not in chosen_ids and dataset_id(e[1]) in active_dataset_ids
        ]
        picker.shuffle(remaining_unseen)
        picker.shuffle(remaining_seen)
        for entry in (remaining_unseen + remaining_seen)[: size - len(selected)]:
            selected.append(entry)
            chosen_ids.add(dataset_id(entry[1]))

    order = {row["id"]: i for i, (_, row) in enumerate(rows)}
    selected.sort(key=lambda e: order[e[1]["id"]])
    return selected


DESCRIPTIONS = {
    "actionflow-meeting_type": "Pair with prompt actionflow-meeting_type: expected = single label, output = single label",
    "actionflow-topics": "Pair with prompt actionflow-topics: expected = comma-separated topics, output = comma-separated topics",
    "actionflow-summary": "Pair with prompt actionflow-summary: expected = 1-2 sentence summary, output = 1-2 sentence summary",
    "actionflow-extract_actions": "Pair with prompt actionflow-extract_actions (or webhook mode=extract_actions): expected = actions JSON",
    "actionflow-guard": "Pair with webhook mode=guard: expected = blocked/route/flags JSON",
    "actionflow-pipeline": "Pair with webhook mode=pipeline (or scripts/evaluate.py): full app response vs full ground truth",
}


def main():
    rows = [
        (number, json.loads(line))
        for number, line in enumerate(open(GOLDEN_FILE, encoding="utf-8"), 1)
        if line.strip()
    ]

    size = int(sys.argv[1]) if len(sys.argv) > 1 else min(DEFAULT_SIZE, len(rows))
    size = max(1, min(size, len(rows)))

    langfuse = get_client()
    for dataset_name in ALL_DATASETS:
        langfuse.create_dataset(name=dataset_name, description=DESCRIPTIONS[dataset_name])

    existing_main = _list_all_items(langfuse, DATASET)
    active_main_ids = {it.id for it in existing_main if _status_value(it) == "ACTIVE"}

    sample = fresh_stratified_sample(rows, size, active_main_ids)
    selected_main_ids = {f"{DATASET}-{row['id']}" for _, row in sample}

    for dataset_name in ALL_DATASETS:
        existing = _list_all_items(langfuse, dataset_name)
        prev_active = {it.id for it in existing if _status_value(it) == "ACTIVE"}
        selected_ids = {f"{dataset_name}-{row['id']}" for _, row in sample}

        for _, row in sample:
            langfuse.create_dataset_item(
                dataset_name=dataset_name,
                id=f"{dataset_name}-{row['id']}",
                status=DatasetStatus.ACTIVE,
                input=dataset_input(row),
                expected_output=dataset_expected_output(dataset_name, row),
                metadata={
                    "category": row["category"],
                    "golden_id": row["id"],
                },
            )

        for item_id in sorted(prev_active - selected_ids):
            langfuse.create_dataset_item(
                dataset_name=dataset_name,
                id=item_id,
                status=DatasetStatus.ARCHIVED,
            )

        exp_sample = dataset_expected_output(dataset_name, sample[0][1])
        shape = sorted(exp_sample) if isinstance(exp_sample, dict) else f"text ({type(exp_sample).__name__})"
        print(f"[{dataset_name:27}] {len(sample)} active | expected = {shape}")

    # Archive any leftover active items in retired datasets so only Option B datasets are active.
    for old_name in LEGACY_DATASETS:
        try:
            old_items = _list_all_items(langfuse, old_name)
        except Exception:
            continue
        archived = 0
        for it in old_items:
            if _status_value(it) == "ACTIVE":
                langfuse.create_dataset_item(
                    dataset_name=old_name,
                    id=it.id,
                    status=DatasetStatus.ARCHIVED,
                )
                archived += 1
        if archived:
            print(f"[{old_name:27}] archived {archived} legacy active items")

    print(
        f"\nRefreshed {len(ALL_DATASETS)} datasets with {len(sample)} cases "
        f"({len(selected_main_ids - active_main_ids)} fresh/unseen, "
        f"{len(active_main_ids - selected_main_ids)} archived)."
    )
    langfuse.flush()


if __name__ == "__main__":
    main()
