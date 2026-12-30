# Conditional routing using RunnableBranch
from langchain_core.runnables import RunnableBranch

from actionflow.followups import (
    clarification_followup_chain,
    injection_hold,
    non_actionable_reply,
    safety_hold,
    standard_followup_chain,
    urgent_followup_chain,
)


def clean_label(label: str) -> str:
    """Normalize labels like 'Planning.' or '\"standup\"' -> 'planning' / 'standup'."""
    return str(label).lower().strip(" .\"'*\n")


def _get_actions(x: dict) -> list:
    res = x.get("actions_result")
    if hasattr(res, "actions"):
        return res.actions
    if isinstance(res, dict):
        return res.get("actions", [])
    return []


# --- Route predicates (checked top to bottom; first match wins) ---

def is_pre_blocked(x: dict) -> bool:
    return bool(x.get("blocked"))


def is_injection(x: dict) -> bool:
    guard = x["guard"]
    return bool(guard.prompt_injection) or "suspected_injection" in x.get("pre_flags", [])


def is_abusive_or_unsafe(x: dict) -> bool:
    return bool(x["guard"].abusive_or_harmful)


def is_non_actionable(x: dict) -> bool:
    if len(_get_actions(x)) == 0:
        return True
    # Only drop extracted tasks when the guard explicitly flags the note as non-actionable
    return not x["guard"].is_actionable


def has_urgent_or_risk(x: dict) -> bool:
    if x["guard"].safety_or_legal_risk or x["guard"].secrets_or_credentials:
        return True
    return any(getattr(item, "priority", None) == "High" for item in _get_actions(x))


def needs_clarification(x: dict) -> bool:
    if x["guard"].fabrication_risk:
        return True
    for item in _get_actions(x):
        owner = str(getattr(item, "owner", "")).strip().lower()
        deadline = str(getattr(item, "deadline", "")).strip().lower()
        if owner in ("", "not_available") or deadline in ("", "not_available"):
            return True
    return False


# Branch 2: picks the follow-up path after parallel analysis completes
followup_branch = RunnableBranch(
    (is_injection, injection_hold),
    (is_abusive_or_unsafe, safety_hold),
    (is_non_actionable, non_actionable_reply),
    (has_urgent_or_risk, urgent_followup_chain),
    (needs_clarification, clarification_followup_chain),
    standard_followup_chain,  # default
)
