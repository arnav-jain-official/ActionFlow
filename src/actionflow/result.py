# Layer 3 deterministic post-guard and final output builder
import re

from actionflow import config
from actionflow.guard import redact_secrets
from actionflow.routing import clean_label, is_abusive_or_unsafe, is_injection

PLACEHOLDERS = {
    "", "none", "null", "n/a", "na", "tbd", "unknown", "unassigned",
    "not specified", "not mentioned", "not available", "not_available", "missing",
}

VAGUE_DEADLINES = {
    "later", "eventually", "someday", "when possible", "when free",
    "if time permits", "spare time", "no rush", "at some point", "no deadline",
}

OWNER_STOPWORDS = {"the", "and", "or", "team", "mr", "ms", "mrs", "dr", "by", "to", "for"}

DEADLINE_SYNONYMS = {
    "eod": {"end of day", "eod", "today"},
    "end of day": {"eod", "end of day", "today"},
    "eow": {"end of week", "eow"},
    "end of week": {"eow", "end of week"},
    "asap": {"asap", "urgent", "immediately", "soon"},
    "tomorrow": {"tomorrow", "tmrw"},
}

TOKEN_RE = re.compile(r"[a-z0-9]+")


def _normalize_missing(value: str | None, *, is_deadline: bool = False) -> str:
    cleaned = re.sub(r"\s+", " ", str(value or "")).strip(" .,:;")
    lower = cleaned.lower()
    if lower in PLACEHOLDERS or (is_deadline and lower in VAGUE_DEADLINES):
        return "not_available"
    return cleaned


def _owner_grounded(owner: str, notes_lower: str) -> bool:
    if owner == "not_available":
        return True
    tokens = [t for t in TOKEN_RE.findall(owner.lower()) if len(t) >= 2 and t not in OWNER_STOPWORDS]
    if not tokens:
        return False
    return all(re.search(rf"\b{re.escape(tok)}\b", notes_lower) for tok in tokens)


def _deadline_grounded(deadline: str, notes_lower: str) -> bool:
    if deadline == "not_available":
        return True
    dl_lower = deadline.lower()
    if dl_lower in notes_lower:
        return True
    for key, equivalents in DEADLINE_SYNONYMS.items():
        if key in dl_lower and any(eq in notes_lower for eq in equivalents):
            return True
    tokens = [t for t in TOKEN_RE.findall(dl_lower) if len(t) >= 2 and t not in {"by", "on", "at", "before", "of", "the", "end"}]
    return bool(tokens) and any(re.search(rf"\b{re.escape(tok)}\b", notes_lower) for tok in tokens)


def _enforce_priority(owner: str, deadline: str, raw_priority: str) -> str:
    """Apply exact project priority rules deterministically."""
    if deadline != "not_available":
        return "High"
    if str(raw_priority).strip().title() == "Low":
        return "Low"
    if owner != "not_available":
        return "Medium"
    return "Low"


def _clean_topics(topics) -> list[str]:
    if not isinstance(topics, list):
        return []
    cleaned = []
    for topic in topics:
        t = clean_label(topic)
        if t and t not in cleaned:
            cleaned.append(t)
    return cleaned[:5]


def build_result(x: dict) -> dict:
    """Apply Layer 3 output guardrails and assemble the final response dict."""
    guard = x["guard"]
    follow_up_obj = x.get("follow_up") or {"route": "standard_followup", "message": ""}
    route = follow_up_obj["route"]
    follow_up, _ = redact_secrets(str(follow_up_obj.get("message", "")).strip())
    summary, _ = redact_secrets(str(x.get("summary", "")).strip())
    notes_lower = str(x.get("notes", "")).lower()

    guard_flags = [
        name for name, found in guard.model_dump().items()
        if found and name != "is_actionable"
    ]
    post_flags: list[str] = []

    blocked = is_injection(x) or is_abusive_or_unsafe(x)
    cleaned_actions: list[dict] = []

    if not blocked and route != "non_actionable":
        raw_items = getattr(x.get("actions_result"), "actions", []) or []
        seen: dict[tuple[str, str], dict] = {}
        priority_rank = {"High": 0, "Medium": 1, "Low": 2}

        for item in raw_items[: config.MAX_ACTIONS]:
            data = item.model_dump() if hasattr(item, "model_dump") else dict(item)
            task = re.sub(r"\s+", " ", str(data.get("task", ""))).strip()
            task, _ = redact_secrets(task)
            if not task:
                continue

            owner = _normalize_missing(data.get("owner"))
            owner, _ = redact_secrets(owner)
            if not _owner_grounded(owner, notes_lower):
                owner = "not_available"
                post_flags.append("ungrounded_owner_removed")

            deadline = _normalize_missing(data.get("deadline"), is_deadline=True)
            deadline, _ = redact_secrets(deadline)
            if not _deadline_grounded(deadline, notes_lower):
                deadline = "not_available"
                post_flags.append("ungrounded_deadline_removed")

            priority = _enforce_priority(owner, deadline, data.get("priority", ""))
            entry = {
                "task": task,
                "owner": owner,
                "deadline": deadline,
                "priority": priority,
            }

            key = (task.lower(), owner.lower())
            if key not in seen or priority_rank[priority] < priority_rank[seen[key]["priority"]]:
                seen[key] = entry

        cleaned_actions = list(seen.values())

    flags = sorted(set(x.get("pre_flags", []) + guard_flags + post_flags))
    has_missing_fields = any(
        a["owner"] == "not_available" or a["deadline"] == "not_available"
        for a in cleaned_actions
    )

    if blocked:
        status = "blocked" if is_injection(x) else "held_for_review"
    elif not cleaned_actions:
        status = "no_actions"
    elif flags or has_missing_fields:
        status = "needs_review"
    else:
        status = "ok"

    risk_flags = {
        "prompt_injection",
        "suspected_injection",
        "abusive_or_harmful",
        "safety_or_legal_risk",
        "secrets_or_credentials",
        "secrets_redacted",
        "fabrication_risk",
        "ungrounded_owner_removed",
        "ungrounded_deadline_removed",
    }
    needs_human_check = blocked or bool(risk_flags.intersection(flags)) or has_missing_fields

    return {
        "actions": cleaned_actions,
        "status": status,
        "route": route,
        "summary": "" if blocked else summary,
        "meeting_type": "blocked" if blocked else clean_label(x.get("meeting_type", "other")),
        "topics": [] if blocked else _clean_topics(x.get("topics", [])),
        "follow_up": follow_up,
        "flags": flags,
        "needs_human_check": needs_human_check,
        "blocked": blocked,
        "action_count": len(cleaned_actions),
    }
