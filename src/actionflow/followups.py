# Follow-up message chains and zero-LLM guardrail handlers
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import RunnableLambda

from actionflow.llm import llm
from actionflow.prompts import get_prompt


def _format_actions(actions_result) -> str:
    items = getattr(actions_result, "actions", None)
    if items is None and isinstance(actions_result, dict):
        items = actions_result.get("actions", [])
    if not items:
        return "No actionable tasks extracted."

    lines = []
    for i, item in enumerate(items, start=1):
        data = item.model_dump() if hasattr(item, "model_dump") else dict(item)
        lines.append(
            f"{i}. {data.get('task', '').strip()} "
            f"| Owner: {data.get('owner', 'not_available')} "
            f"| Deadline: {data.get('deadline', 'not_available')} "
            f"| Priority: {data.get('priority', 'Low')}"
        )
    return "\n".join(lines)


def _format_flags(x: dict) -> str:
    guard_flags = [
        name for name, found in x["guard"].model_dump().items()
        if found and name != "is_actionable"
    ]
    all_flags = sorted(set(x.get("pre_flags", []) + guard_flags))
    return ", ".join(all_flags) if all_flags else "none"


def _build_followup_input(x: dict) -> dict:
    return {
        "summary": x.get("summary", "").strip() or "No summary available.",
        "actions_text": _format_actions(x.get("actions_result")),
        "flags_text": _format_flags(x),
    }


def _make_followup_chain(prompt_name: str, route: str):
    # Fetch prompt at runtime so Langfuse prompt/label changes apply without restart.
    def _run(x):
        chain = RunnableLambda(_build_followup_input) | get_prompt(prompt_name) | llm | StrOutputParser()
        return {"route": route, "message": chain.invoke(x).strip()}

    return RunnableLambda(_run)


# LLM-backed follow-up generators selected by RunnableBranch
urgent_followup_chain = _make_followup_chain("urgent_followup", "urgent_followup")
clarification_followup_chain = _make_followup_chain("clarification_followup", "clarification_followup")
standard_followup_chain = _make_followup_chain("standard_followup", "standard_followup")

# Zero-LLM handlers for blocked / non-actionable routes
injection_hold = RunnableLambda(
    lambda x: {
        "route": "injection_hold",
        "message": "HELD: Possible prompt injection detected. No tasks were extracted; please review the input manually.",
    }
)

safety_hold = RunnableLambda(
    lambda x: {
        "route": "safety_hold",
        "message": "HELD: Abusive or sensitive content detected. Flagged for human review before sharing.",
    }
)

non_actionable_reply = RunnableLambda(
    lambda x: {
        "route": "non_actionable",
        "message": "No actionable tasks were found in these notes.",
    }
)


def pre_guard_blocked_response(x: dict) -> dict:
    """Returned immediately by pre_guard_branch without calling Gemini."""
    return {
        "actions": [],
        "status": "blocked",
        "route": "pre_guard_blocked",
        "summary": x.get("block_reason") or "Input blocked by pre-guard checks.",
        "meeting_type": "blocked",
        "topics": [],
        "follow_up": x.get("block_reason") or "Input rejected before processing.",
        "flags": sorted(set(x.get("pre_flags", []))),
        "needs_human_check": True,
        "blocked": True,
        "action_count": 0,
    }
