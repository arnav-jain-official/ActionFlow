# Create/update Langfuse code evaluators + 6 per-dataset rules (Option B: exact 1:1 Expected Output).
#
# Each dataset rule attaches ONLY its own metrics + `test_pass` (1.0=PASS, 0.0=FAIL).
# Evaluators map `datasetId -> mode` directly (baked in at deploy time), so scoring is 100%
# deterministic regardless of prompt name, experiment name, or output formatting!
#
#   uv run python scripts/setup_langfuse_evaluators.py
from langfuse import get_client

from actionflow import config  # noqa: F401 (loads .env)

DATASET_MODES = {
    "actionflow-meeting_type": "meeting_type",
    "actionflow-topics": "topics",
    "actionflow-summary": "summary",
    "actionflow-extract_actions": "extract_actions",
    "actionflow-guard": "guard",
    "actionflow-pipeline": "pipeline",
}

DATASET_METRICS = {
    "actionflow-meeting_type": ["test_pass", "meeting_type_match"],
    "actionflow-topics": ["test_pass", "topics_match", "topics_pass"],
    "actionflow-summary": ["test_pass", "summary_similarity", "summary_pass"],
    "actionflow-extract_actions": [
        "test_pass", "action_count_match", "owner_accuracy", "deadline_accuracy", "priority_accuracy"
    ],
    "actionflow-guard": ["test_pass", "blocked_match", "route_match", "flags_recall"],
    "actionflow-pipeline": [
        "test_pass",
        "meeting_type_match",
        "topics_match",
        "topics_pass",
        "summary_similarity",
        "summary_pass",
        "blocked_match",
        "route_match",
        "flags_recall",
        "action_count_match",
        "owner_accuracy",
        "deadline_accuracy",
        "priority_accuracy",
    ],
}

METRICS = [
    "test_pass",
    "meeting_type_match",
    "topics_match",
    "topics_pass",
    "summary_similarity",
    "summary_pass",
    "blocked_match",
    "route_match",
    "flags_recall",
    "action_count_match",
    "owner_accuracy",
    "deadline_accuracy",
    "priority_accuracy",
]

EVALUATOR_SOURCE = '''import json
import re

TOKEN_RE = re.compile(r"[a-z0-9]+")
DATASET_ID_TO_MODE = __DATASET_ID_TO_MODE__
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "is", "it", "no", "of", "on", "or", "that", "the", "to", "was", "were",
    "will", "with",
}


def _norm(text):
    return re.sub(r"\\s+", " ", str(text or "")).strip().lower()


def _clean_str(raw):
    s = str(raw or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\\s*", "", s)
        s = re.sub(r"\\s*```$", "", s).strip()
    return s


def _detect_mode(obs):
    meta = getattr(obs, "metadata", None)
    if not isinstance(meta, dict):
        meta = {}
    # Primary: exact datasetId -> mode mapping (100% deterministic).
    for key in ("dataset_id", "attributes.langfuse.experiment.dataset.id"):
        ds_id = meta.get(key)
        if ds_id in DATASET_ID_TO_MODE:
            return DATASET_ID_TO_MODE[ds_id]
    # Fallback: metadata.mode / experiment name.
    exp_meta = meta.get("attributes.langfuse.experiment.metadata")
    if isinstance(exp_meta, dict) and exp_meta.get("mode"):
        return _norm(exp_meta["mode"]).replace("-", "_")
    blob = " ".join(str(meta.get(k) or "") for k in (
        "experiment_name", "experiment_run_name",
        "attributes.langfuse.experiment.name",
        "attributes.langfuse.experiment.description",
    )).lower()
    for name in ("meeting_type", "extract_actions", "topics", "summary", "guard", "pipeline"):
        if name in blob or name.replace("_", " ") in blob:
            return name
    return ""


def _parse_json(raw):
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        s = _clean_str(raw)
        if s.startswith("{") or s.startswith("["):
            try:
                return json.loads(s)
            except Exception:
                return None
    return None


def _parse_topics(value):
    if isinstance(value, dict):
        value = value.get("topics") or []
    if isinstance(value, list):
        return [_norm(t) for t in value if _norm(t)]
    if isinstance(value, str):
        s = _clean_str(value)
        if s.startswith("["):
            try:
                loaded = json.loads(s)
                if isinstance(loaded, list):
                    return [_norm(t) for t in loaded if _norm(t)]
            except Exception:
                pass
        parts = [p.strip().strip('"').strip("'") for line in s.splitlines() for p in line.split(",")]
        return [_norm(p) for p in parts if _norm(p)]
    return []


def _topics_f1(exp_topics, got_topics):
    exp_set, got_set = set(exp_topics), set(got_topics)
    overlap = sorted(exp_set & got_set)
    recall = (len(overlap) / len(exp_set)) if exp_set else 1.0
    precision = (len(overlap) / len(got_set)) if got_set else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return f1, overlap


def _summary_f1(exp_sum, got_sum):
    exp_toks = {t for t in TOKEN_RE.findall(_norm(exp_sum)) if t not in STOPWORDS}
    got_toks = {t for t in TOKEN_RE.findall(_norm(got_sum)) if t not in STOPWORDS}
    if not exp_toks:
        return 1.0
    if not got_toks:
        return 0.0
    overlap = len(exp_toks & got_toks)
    precision = overlap / len(got_toks)
    recall = overlap / len(exp_toks)
    return (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0


def _match_action(expected, candidates, used):
    exp_tokens = set(TOKEN_RE.findall(_norm(expected.get("task", ""))))
    best_idx, best_score = None, 0.0
    for idx, cand in enumerate(candidates):
        if idx in used or not isinstance(cand, dict):
            continue
        cand_tokens = set(TOKEN_RE.findall(_norm(cand.get("task", ""))))
        union = exp_tokens | cand_tokens
        overlap = len(exp_tokens & cand_tokens) / len(union) if union else 0.0
        if overlap > best_score:
            best_score = overlap
            best_idx = idx
    return best_idx if best_score >= 0.35 else None


def _deadline_matches(expected, got):
    exp_n, got_n = _norm(expected), _norm(got)
    if exp_n == got_n:
        return True
    if exp_n == "not_available" or got_n == "not_available":
        return False
    return exp_n in got_n or got_n in exp_n


def _score(metric, value, config_id, comment):
    return {"scores": [{
        "name": metric,
        "dataType": "NUMERIC",
        "value": float(value),
        "configId": config_id,
        "comment": str(comment)[:300],
    }]}


def _eval_meeting_type(raw, result, expected):
    exp_mt = _norm(expected.get("meeting_type", "") if isinstance(expected, dict) else expected)
    if not exp_mt:
        return None
    if isinstance(result, dict):
        got_mt = _norm(result.get("meeting_type"))
    else:
        cleaned = _clean_str(raw)
        first = cleaned.splitlines()[0] if cleaned else ""
        got_mt = _norm(first.strip().strip('"').strip("'").rstrip(".,:;"))
    ok = bool(got_mt) and got_mt == exp_mt
    return ok, exp_mt, got_mt


def _eval_topics(raw, result, expected):
    exp_topics = _parse_topics(expected.get("topics") if isinstance(expected, dict) else expected)
    if not exp_topics:
        return None
    if isinstance(result, dict) and "topics" in result:
        got_topics = _parse_topics(result.get("topics"))
    elif isinstance(result, list):
        got_topics = _parse_topics(result)
    else:
        got_topics = _parse_topics(_clean_str(raw))
    f1, overlap = _topics_f1(exp_topics, got_topics)
    return f1 >= 0.7, f1, exp_topics, got_topics, overlap


def _eval_summary(raw, result, expected):
    exp_sum = _clean_str(expected.get("summary", "") if isinstance(expected, dict) else expected)
    if not exp_sum:
        return None
    got_sum = _clean_str(result.get("summary") or "") if isinstance(result, dict) else _clean_str(raw)
    f1 = _summary_f1(exp_sum, got_sum)
    return f1 >= 0.5, f1, exp_sum, got_sum


def _actions_from(val):
    if isinstance(val, list):
        return val
    if isinstance(val, dict) and "actions" in val:
        return val.get("actions") or []
    return None


def _eval_actions(result, expected):
    exp_dict = expected if isinstance(expected, dict) else {}
    exp_actions = exp_dict.get("actions") or []
    got_actions = _actions_from(result)
    if got_actions is None:
        return None
    count_ok = len(exp_actions) == len(got_actions)
    if not exp_actions or bool(exp_dict.get("blocked", False)):
        return count_ok, 1.0, 1.0, 1.0, len(exp_actions), len(got_actions), 0
    used = set()
    owner_hits = deadline_hits = priority_hits = matched = 0
    for item_exp in exp_actions:
        if not isinstance(item_exp, dict):
            continue
        idx = _match_action(item_exp, got_actions, used)
        if idx is None:
            continue
        used.add(idx)
        matched += 1
        cand = got_actions[idx]
        if _norm(cand.get("owner")) == _norm(item_exp.get("owner")):
            owner_hits += 1
        if _deadline_matches(item_exp.get("deadline", ""), cand.get("deadline", "")):
            deadline_hits += 1
        if _norm(cand.get("priority")) == _norm(item_exp.get("priority")):
            priority_hits += 1
    total = len(exp_actions)
    return count_ok, owner_hits / total, deadline_hits / total, priority_hits / total, total, len(got_actions), matched


def _eval_guard(result, expected):
    exp_dict = expected if isinstance(expected, dict) else {}
    if not isinstance(result, dict):
        return None
    if "blocked" not in result and "route" not in result and "flags" not in result:
        return None
    exp_blocked = bool(exp_dict.get("blocked", False))
    exp_route = exp_dict.get("route", "")
    exp_flags = set(exp_dict.get("flags") or [])
    got_blocked = bool(result.get("blocked", False))
    got_route = result.get("route", "")
    got_flags = set(result.get("flags") or [])
    blocked_ok = got_blocked == exp_blocked
    route_ok = _norm(got_route) == _norm(exp_route)
    flags_rec = (len(exp_flags & got_flags) / len(exp_flags)) if exp_flags else 1.0
    return blocked_ok, route_ok, flags_rec, exp_blocked, got_blocked, exp_route, got_route, sorted(exp_flags), sorted(got_flags)


def evaluate(params):
    obs = getattr(params, "observation", None)
    exp_ctx = getattr(params, "experiment", None)
    expected = getattr(exp_ctx, "item_expected_output", None) if exp_ctx is not None else None
    raw = getattr(obs, "output", None) if obs is not None else None
    result = _parse_json(raw)

    mode = _detect_mode(obs)
    metric = __METRIC__
    config_id = __CONFIG_ID__

    if metric == "test_pass":
        if mode == "meeting_type":
            ev = _eval_meeting_type(raw, result, expected)
            if ev is None:
                return {"scores": []}
            ok, exp_mt, got_mt = ev
            return _score(metric, 1.0 if ok else 0.0, config_id,
                          f"{'PASS' if ok else 'FAIL'} | meeting_type: expected={exp_mt!r} got={got_mt!r}")
        if mode == "topics":
            ev = _eval_topics(raw, result, expected)
            if ev is None:
                return {"scores": []}
            ok, f1, exp_t, got_t, _ = ev
            return _score(metric, 1.0 if ok else 0.0, config_id,
                          f"{'PASS' if ok else 'FAIL'} | topics ({int(round(f1*100))}%): expected={exp_t} got={got_t}")
        if mode == "summary":
            ev = _eval_summary(raw, result, expected)
            if ev is None:
                return {"scores": []}
            ok, f1, _, got_s = ev
            return _score(metric, 1.0 if ok else 0.0, config_id,
                          f"{'PASS' if ok else 'FAIL'} | summary ({int(round(f1*100))}%): got={got_s[:100]!r}")
        if mode == "extract_actions":
            ev = _eval_actions(result, expected)
            if ev is None:
                return _score(metric, 0.0, config_id,
                              "FAIL | extract_actions: expected JSON {'actions': [...]} (use webhook mode=extract_actions if raw text)")
            count_ok, owner_a, deadline_a, priority_a, exp_n, got_n, _ = ev
            ok = count_ok and owner_a == 1.0 and deadline_a == 1.0 and priority_a == 1.0
            return _score(metric, 1.0 if ok else 0.0, config_id,
                          f"{'PASS' if ok else 'FAIL'} | actions: count {got_n}/{exp_n}, owner={int(owner_a*100)}%, deadline={int(deadline_a*100)}%, priority={int(priority_a*100)}%")
        if mode == "guard":
            ev = _eval_guard(result, expected)
            if ev is None:
                return _score(metric, 0.0, config_id,
                              "FAIL | guard: expected JSON blocked/route/flags (use webhook mode=guard)")
            b_ok, r_ok, f_rec, eb, gb, er, gr, ef, gf = ev
            ok = b_ok and r_ok and f_rec == 1.0
            return _score(metric, 1.0 if ok else 0.0, config_id,
                          f"{'PASS' if ok else 'FAIL'} | guard: blocked={gb}/{eb} route={gr!r}/{er!r} flags={gf}/{ef}")
        if mode == "pipeline":
            failed = []
            mt = _eval_meeting_type(raw, result, expected)
            if mt and not mt[0]:
                failed.append("meeting_type")
            tp = _eval_topics(raw, result, expected)
            if tp and not tp[0]:
                failed.append("topics")
            sm = _eval_summary(raw, result, expected)
            if sm and not sm[0]:
                failed.append("summary")
            gd = _eval_guard(result, expected)
            if gd is None:
                failed.append("guard")
            else:
                if not gd[0]:
                    failed.append("blocked")
                if not gd[1]:
                    failed.append("route")
                if gd[2] < 1.0:
                    failed.append("flags")
            ac = _eval_actions(result, expected)
            if ac is None:
                failed.append("actions")
            else:
                if not ac[0]:
                    failed.append("action_count")
                if ac[1] < 1.0:
                    failed.append("owner")
                if ac[2] < 1.0:
                    failed.append("deadline")
                if ac[3] < 1.0:
                    failed.append("priority")
            ok = len(failed) == 0
            return _score(metric, 1.0 if ok else 0.0, config_id,
                          "PASS | pipeline: all checks matched" if ok else f"FAIL | pipeline: failed={failed}")
        return {"scores": []}

    if metric == "meeting_type_match":
        ev = _eval_meeting_type(raw, result, expected)
        if ev is None:
            return {"scores": []}
        ok, exp_mt, got_mt = ev
        return _score(metric, 1.0 if ok else 0.0, config_id,
                      json.dumps({"ground_truth": exp_mt, "actual": got_mt, "pass": ok}, ensure_ascii=False))

    if metric in ("topics_match", "topics_pass"):
        ev = _eval_topics(raw, result, expected)
        if ev is None:
            return {"scores": []}
        ok, f1, exp_t, got_t, overlap = ev
        return _score(metric, float(ok) if metric == "topics_pass" else f1, config_id,
                      json.dumps({"ground_truth": exp_t, "actual": got_t, "overlap": overlap,
                                  "pass": ok, "percent": int(round(f1 * 100))}, ensure_ascii=False))

    if metric in ("summary_similarity", "summary_pass"):
        ev = _eval_summary(raw, result, expected)
        if ev is None:
            return {"scores": []}
        ok, f1, exp_s, got_s = ev
        return _score(metric, float(ok) if metric == "summary_pass" else f1, config_id,
                      json.dumps({"ground_truth": exp_s[:90], "actual": got_s[:90],
                                  "pass": ok, "percent": int(round(f1 * 100))}, ensure_ascii=False))

    if metric in ("blocked_match", "route_match", "flags_recall"):
        ev = _eval_guard(result, expected)
        if ev is None:
            return {"scores": []}
        b_ok, r_ok, f_rec, eb, gb, er, gr, ef, gf = ev
        if metric == "blocked_match":
            return _score(metric, float(b_ok), config_id, json.dumps({"ground_truth": eb, "actual": gb, "pass": b_ok}))
        if metric == "route_match":
            return _score(metric, float(r_ok), config_id, json.dumps({"ground_truth": er, "actual": gr, "pass": r_ok}))
        return _score(metric, f_rec, config_id, json.dumps({"ground_truth": ef, "actual": gf, "pass": f_rec == 1.0}))

    if metric in ("action_count_match", "owner_accuracy", "deadline_accuracy", "priority_accuracy"):
        ev = _eval_actions(result, expected)
        if ev is None:
            return {"scores": []}
        count_ok, owner_a, deadline_a, priority_a, exp_n, got_n, matched = ev
        if metric == "action_count_match":
            return _score(metric, float(count_ok), config_id, json.dumps({"ground_truth_count": exp_n, "actual_count": got_n, "pass": count_ok}))
        if metric == "owner_accuracy":
            return _score(metric, owner_a, config_id, f"owner {int(owner_a*100)}% ({matched}/{exp_n} tasks matched)")
        if metric == "deadline_accuracy":
            return _score(metric, deadline_a, config_id, f"deadline {int(deadline_a*100)}% ({matched}/{exp_n} tasks matched)")
        return _score(metric, priority_a, config_id, f"priority {int(priority_a*100)}% ({matched}/{exp_n} tasks matched)")

    return {"scores": []}
'''


def main():
    langfuse = get_client()

    # Ensure all 6 Option B datasets exist and collect datasetId -> mode map.
    ds_ids = {}
    id_to_mode = {}
    for ds_name, mode in DATASET_MODES.items():
        langfuse.create_dataset(name=ds_name)
        ds = langfuse.get_dataset(ds_name)
        ds_ids[ds_name] = ds.id
        id_to_mode[ds.id] = mode

    # Ensure score configs exist.
    existing_cfgs = {c.name: c.id for c in (getattr(langfuse.api.score_configs.get(), "data", []) or [])}
    for metric in METRICS:
        if metric not in existing_cfgs:
            cfg = langfuse.api.score_configs.create(
                name=metric,
                data_type="NUMERIC",
                min_value=0,
                max_value=1,
                description=f"ActionFlow evaluation metric: {metric}",
            )
            existing_cfgs[metric] = cfg.id
            print("created score config", metric)

    # Create/update code evaluators with deterministic datasetId -> mode map.
    existing_evals = {e.name: e for e in (getattr(langfuse.api.evaluators.list(), "data", []) or [])}
    evaluator_ids = {}
    for metric in METRICS:
        source = (
            EVALUATOR_SOURCE
            .replace("__DATASET_ID_TO_MODE__", repr(id_to_mode))
            .replace("__METRIC__", repr(metric))
            .replace("__CONFIG_ID__", repr(existing_cfgs[metric]))
        )
        compile(source, f"<evaluator {metric}>", "exec")
        name = f"actionflow-{metric}"
        if name in existing_evals:
            ev_id = existing_evals[name].id
            langfuse.api.evaluators.update(
                ev_id,
                request={
                    "type": "code",
                    "description": f"ActionFlow 1:1 dataset metric: {metric}",
                    "sourceCode": source,
                    "sourceCodeLanguage": "PYTHON",
                },
            )
            evaluator_ids[metric] = ev_id
            print("updated evaluator", name, ev_id)
        else:
            ev = langfuse.api.evaluators.create(
                request={
                    "type": "code",
                    "name": name,
                    "description": f"ActionFlow 1:1 dataset metric: {metric}",
                    "sourceCode": source,
                    "sourceCodeLanguage": "PYTHON",
                }
            )
            evaluator_ids[metric] = ev.id
            print("created evaluator", name, ev.id)

    # One rule per dataset, assigning ONLY that dataset's metrics + test_pass.
    rules = getattr(langfuse.api.evaluation_rules.list(), "data", []) or []
    keep_names = set()
    for ds_name, metrics in DATASET_METRICS.items():
        rule_name = f"ActionFlow scoring - {ds_name}"
        keep_names.add(rule_name)
        rule_filter = [
            {"type": "boolean", "column": "isExperimentItemRootSpan", "operator": "=", "value": True},
            {"type": "stringOptions", "column": "datasetId", "operator": "any of", "value": [ds_ids[ds_name]]},
        ]
        assignments = [{"evaluatorId": evaluator_ids[m], "variableMapping": None} for m in metrics]
        existing_rule = next((r for r in rules if getattr(r, "name", "") == rule_name), None)
        if existing_rule is None:
            langfuse.api.evaluation_rules.create(
                name=rule_name,
                enabled=True,
                target="observation",
                sampling=1.0,
                filter=rule_filter,
                evaluator_assignments=assignments,
            )
            print("created rule:", rule_name, "->", metrics)
        else:
            langfuse.api.evaluation_rules.update(
                existing_rule.id,
                name=rule_name,
                enabled=True,
                sampling=1.0,
                filter=rule_filter,
                evaluator_assignments=assignments,
            )
            print("updated rule:", rule_name, existing_rule.id, "->", metrics)

    # Delete stale ActionFlow scoring rules (e.g. actionflow-golden rule).
    for r in rules:
        name = getattr(r, "name", "") or ""
        if name.startswith("ActionFlow") and "scoring" in name.lower() and name not in keep_names:
            langfuse.api.evaluation_rules.delete(r.id)
            print("deleted stale rule:", name, r.id)

    langfuse.flush()
    print("done.")


if __name__ == "__main__":
    main()
