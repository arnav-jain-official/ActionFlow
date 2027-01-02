# Runs ActionFlow via Langfuse dataset experiments (used by scripts/evaluate.py).
#
# Each experiment mode produces ONLY its own kind of output, matching that mode's ground truth:
#   pipeline         -> full app response (actions, route, blocked, flags, meeting_type, topics, summary, ...)
#   meeting_type     -> {"meeting_type": <actual>, "ground_truth_meeting_type": ..., "pass": ..., "percent_correct": ...}
#   topics           -> {"topics": [...], "ground_truth_topics": [...], "overlap": [...], "pass": ..., "percent_correct": ...}
#   summary          -> {"summary": <actual>, "ground_truth_summary": ..., "pass": ..., "percent_correct": ...}
#   extract_actions  -> {"actions": [...], "ground_truth_actions": [...], "pass": ..., "percent_correct": ...}
#   guard            -> {"blocked": ..., "route": ..., "flags": [...], "ground_truth": {...}, "pass": ..., "percent_correct": ...}
#
# Scores are produced by server-side Langfuse code evaluators linked to per-dataset
# evaluation rules (see scripts/setup_langfuse_evaluators.py).
import json
import logging
import re
from typing import Any

from langfuse import get_client

from actionflow.pipeline import pipeline

logger = logging.getLogger("actionflow.experiment_runner")

DATASET = "actionflow-pipeline"
EXPERIMENT_NAME = "ActionFlow Pipeline"
MODES = ("pipeline", "meeting_type", "topics", "extract_actions", "guard", "summary")


def _norm(text: Any) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _clean_str(raw: Any) -> str:
    s = str(raw or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    return s


def _item_expected(item) -> dict:
    exp_out = getattr(item, "expected_output", None)
    meta = getattr(item, "metadata", None)
    result = dict(meta) if isinstance(meta, dict) else {}
    if isinstance(exp_out, dict):
        result.update(exp_out)
    return result


def _expected_meeting_type(item) -> str:
    exp_out = getattr(item, "expected_output", None)
    if isinstance(exp_out, str):
        return _norm(exp_out)
    exp = _item_expected(item)
    return _norm(exp.get("meeting_type") or exp.get("expected_meeting_type") or "")


def _expected_topics(item) -> list[str]:
    exp_out = getattr(item, "expected_output", None)
    if isinstance(exp_out, (str, list)):
        raw = exp_out
    else:
        exp = _item_expected(item)
        raw = exp.get("topics") or exp.get("expected_topics") or []
    if isinstance(raw, str):
        s = _clean_str(raw)
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except Exception:
                raw = [p.strip() for p in s.replace("\n", ",").split(",")]
        else:
            raw = [p.strip() for p in s.replace("\n", ",").split(",")]
    if isinstance(raw, dict):
        raw = raw.get("topics") or []
    return [_norm(t) for t in (raw or []) if _norm(t)]


def _expected_summary(item) -> str:
    exp_out = getattr(item, "expected_output", None)
    if isinstance(exp_out, str):
        return _clean_str(exp_out)
    exp = _item_expected(item)
    return _clean_str(exp.get("summary") or exp.get("expected_summary") or "")


_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "is", "it", "no", "of", "on", "or", "that", "the", "to", "was", "were",
    "will", "with",
}


def _summary_overlap_f1(expected: str, actual: str) -> tuple[bool, int]:
    exp_toks = {t for t in re.findall(r"[a-z0-9]+", _norm(expected)) if t not in _STOPWORDS}
    got_toks = {t for t in re.findall(r"[a-z0-9]+", _norm(actual)) if t not in _STOPWORDS}
    if not exp_toks:
        return True, 100
    if not got_toks:
        return False, 0
    overlap = len(exp_toks & got_toks)
    precision = overlap / len(got_toks)
    recall = overlap / len(exp_toks)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    pct = int(round(f1 * 100))
    return pct >= 50, pct


def _match_action(expected: dict, candidates: list[dict], used: set[int]) -> int | None:
    exp_tokens = set(re.findall(r"[a-z0-9]+", _norm(expected.get("task", ""))))
    best_idx, best_score = None, 0.0
    for idx, cand in enumerate(candidates):
        if idx in used or not isinstance(cand, dict):
            continue
        cand_tokens = set(re.findall(r"[a-z0-9]+", _norm(cand.get("task", ""))))
        union = exp_tokens | cand_tokens
        overlap = len(exp_tokens & cand_tokens) / len(union) if union else 0.0
        if overlap > best_score:
            best_score, best_idx = overlap, idx
    return best_idx if best_score >= 0.35 else None


def _deadline_matches(expected: str, got: str) -> bool:
    exp_n, got_n = _norm(expected), _norm(got)
    if exp_n == got_n:
        return True
    if exp_n == "not_available" or got_n == "not_available":
        return False
    return exp_n in got_n or got_n in exp_n


def _action_accuracy(expected_actions: list[dict], got_actions: list[dict]) -> tuple[bool, int, str]:
    """Return (pass, percent_correct, explanation) for extracted actions."""
    count_ok = len(expected_actions) == len(got_actions)
    if not expected_actions:
        return count_ok, (100 if count_ok else 0), f"expected 0 actions, got {len(got_actions)}"
    used: set[int] = set()
    hits = 0
    for exp in expected_actions:
        if not isinstance(exp, dict):
            continue
        idx = _match_action(exp, got_actions, used)
        if idx is None:
            continue
        used.add(idx)
        cand = got_actions[idx]
        if (
            _norm(cand.get("owner")) == _norm(exp.get("owner"))
            and _deadline_matches(exp.get("deadline", ""), cand.get("deadline", ""))
            and _norm(cand.get("priority")) == _norm(exp.get("priority"))
        ):
            hits += 1
    pct = int(round(100 * hits / len(expected_actions)))
    return (count_ok and hits == len(expected_actions)), pct, f"{hits}/{len(expected_actions)} actions fully matched"


def _notes_of(item) -> str:
    item_input = getattr(item, "input", None)
    return str(item_input.get("notes", str(item_input)) if isinstance(item_input, dict) else item_input)


def pipeline_task(*, item, **kwargs) -> dict:
    """Full app pipeline: response vs golden ground truth."""
    return pipeline.invoke(
        {"notes": _notes_of(item)},
        config={"metadata": {"langfuse_tags": ["experiment", "actionflow", "pipeline"]}},
    )


def meeting_type_task(*, item, **kwargs) -> dict:
    """Meeting-type only: real app classification vs ground-truth label."""
    from actionflow.analysis import make_text_chain

    predicted = make_text_chain("meeting_type").invoke(
        {"notes": _notes_of(item)},
        config={"metadata": {"langfuse_tags": ["experiment", "meeting-type"]}},
    )
    predicted = _norm(_clean_str(predicted).splitlines()[0].strip().strip('"').strip("'").rstrip(".,:;"))
    expected = _expected_meeting_type(item)
    passed = (predicted == expected) if expected else None
    return {
        "meeting_type": predicted,                    # actual (application output)
        "ground_truth_meeting_type": expected,        # ground truth
        "pass": passed,                               # true / false
        "percent_correct": (100 if passed else 0) if passed is not None else None,
    }


def topics_task(*, item, **kwargs) -> dict:
    """Topics only: real app topics vs ground-truth topics."""
    from actionflow.analysis import topics_chain

    predicted = topics_chain.invoke(
        {"notes": _notes_of(item)},
        config={"metadata": {"langfuse_tags": ["experiment", "topics"]}},
    )
    if isinstance(predicted, str):
        s = _clean_str(predicted)
        if s.startswith("["):
            try:
                predicted = json.loads(s)
            except Exception:
                predicted = [p.strip() for p in s.replace("\n", ",").split(",")]
        else:
            predicted = [p.strip() for p in s.replace("\n", ",").split(",")]
    predicted = [_norm(t) for t in (predicted or []) if _norm(t)]
    expected = _expected_topics(item)

    exp_set, got_set = set(expected), set(predicted)
    overlap = sorted(exp_set & got_set)
    recall = (len(overlap) / len(exp_set)) if exp_set else 1.0
    precision = (len(overlap) / len(got_set)) if got_set else 0.0
    score = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    pct = int(round(score * 100))
    return {
        "topics": predicted,                          # actual (application output)
        "ground_truth_topics": expected,              # ground truth
        "overlap": overlap,
        "pass": pct >= 70,
        "percent_correct": pct,
    }


def extract_actions_task(*, item, **kwargs) -> dict:
    """Action extraction only: real app actions vs ground-truth actions."""
    result = pipeline.invoke(
        {"notes": _notes_of(item)},
        config={"metadata": {"langfuse_tags": ["experiment", "extract-actions"]}},
    )
    predicted = result.get("actions", [])
    expected = _item_expected(item).get("actions") or []
    passed, pct, explanation = _action_accuracy(expected, predicted)
    return {
        "actions": predicted,                         # actual (application output)
        "ground_truth_actions": expected,             # ground truth
        "pass": passed,
        "percent_correct": pct,
        "detail": explanation,
    }


def guard_task(*, item, **kwargs) -> dict:
    """Guardrails only: real app blocked/route/flags vs ground truth."""
    result = pipeline.invoke(
        {"notes": _notes_of(item)},
        config={"metadata": {"langfuse_tags": ["experiment", "guard"]}},
    )
    exp = _item_expected(item)
    expected = {
        "blocked": bool(exp.get("blocked", False)),
        "route": exp.get("route", ""),
        "flags": exp.get("flags", []),
    }
    actual = {
        "blocked": bool(result.get("blocked", False)),
        "route": result.get("route", ""),
        "flags": result.get("flags", []),
    }
    hits = sum(
        int(actual[k] == expected[k]) if k != "flags" else int(set(expected[k]) == set(actual[k]))
        for k in ("blocked", "route", "flags")
    )
    pct = int(round(100 * hits / 3))
    return {
        **actual,                                     # actual (application output)
        "ground_truth": expected,                     # ground truth
        "pass": hits == 3,
        "percent_correct": pct,
    }


def summary_task(*, item, **kwargs) -> dict:
    """Summary only: real app summary vs ground-truth summary."""
    from actionflow.analysis import make_text_chain

    predicted = _clean_str(
        make_text_chain("summary").invoke(
            {"notes": _notes_of(item)},
            config={"metadata": {"langfuse_tags": ["experiment", "summary"]}},
        )
    )
    expected = _expected_summary(item)
    passed, pct = _summary_overlap_f1(expected, predicted)
    return {
        "summary": predicted,                         # actual (application output)
        "ground_truth_summary": expected,             # ground truth
        "pass": passed,
        "percent_correct": pct,
    }


MODE_CONFIG = {
    "pipeline": (pipeline_task, "ActionFlow Pipeline", "Full ActionFlow application response vs golden ground truth."),
    "meeting_type": (meeting_type_task, "ActionFlow Meeting Type", "Meeting type: ground truth vs actual (pass/fail, percent)."),
    "topics": (topics_task, "ActionFlow Topics", "Topics: ground truth vs actual (overlap, pass/fail, percent)."),
    "extract_actions": (extract_actions_task, "ActionFlow Extract Actions", "Action extraction: ground truth vs actual (pass/fail, percent)."),
    "guard": (guard_task, "ActionFlow Guard", "Guardrails: ground truth vs actual blocked/route/flags (pass/fail, percent)."),
    "summary": (summary_task, "ActionFlow Summary", "Summary: ground truth vs actual (token F1 overlap, pass/fail, percent)."),
}


def active_items(dataset) -> list:
    items = []
    for item in dataset.items:
        status = getattr(item, "status", "ACTIVE")
        status_value = getattr(status, "value", status)
        if status_value == "ACTIVE":
            items.append(item)
    return items


def select_items(items: list, limit: int | None = None, item_ids: list[str] | None = None) -> list:
    if item_ids:
        wanted = set(item_ids)
        return [it for it in items if it.id in wanted]
    if limit and limit > 0 and limit < len(items):
        # Evenly spaced slice so every category stays represented.
        return [items[i * len(items) // limit] for i in range(limit)]
    return items


def run_dataset_experiment(
    dataset_name: str = DATASET,
    *,
    limit: int | None = None,
    item_ids: list[str] | None = None,
    max_concurrency: int = 2,
    mode: str = "pipeline",
    description: str | None = None,
) -> Any:
    """Run an ActionFlow experiment on a Langfuse dataset.

    mode: one of pipeline | meeting_type | topics | extract_actions | guard.
    Every mode produces ONLY its own kind of output with ground truth + pass/percent.
    """
    langfuse = get_client()
    dataset = langfuse.get_dataset(dataset_name)
    items = select_items(active_items(dataset), limit=limit, item_ids=item_ids)
    if not items:
        raise ValueError(f"Dataset '{dataset_name}' has no active items matching the selection.")

    mode = str(mode or "pipeline").strip().lower().replace("-", "_")
    if mode not in MODE_CONFIG:
        mode = "pipeline"
    task, name, desc = MODE_CONFIG[mode]
    desc = description or desc

    logger.info("Starting %s experiment on %s (%d items, concurrency=%d)", mode, dataset_name, len(items), max_concurrency)
    result = langfuse.run_experiment(
        name=name,
        description=desc,
        data=items,
        task=task,
        max_concurrency=max(1, min(int(max_concurrency), 5)),
        metadata={"trigger": "langfuse", "pipeline": "actionflow", "mode": mode},
    )
    langfuse.flush()
    url = getattr(result, "experiment_url", None)
    logger.info("Finished experiment '%s' (%d items). URL: %s", result.run_name, len(result.item_results), url)
    return result
