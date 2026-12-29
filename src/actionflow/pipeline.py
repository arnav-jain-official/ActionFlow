# Full LCEL pipeline assembling Runnables + Langfuse tracing
import os

from langchain_core.runnables import RunnableBranch, RunnableLambda, RunnablePassthrough
from langfuse.langchain import CallbackHandler

from actionflow import config  # noqa: F401  (loads .env and Langfuse keys)
from actionflow.analysis import analysis
from actionflow.followups import pre_guard_blocked_response
from actionflow.guard import preprocess_and_preguard
from actionflow.result import build_result
from actionflow.routing import followup_branch, is_pre_blocked

# Core LLM pipeline: parallel analysis -> conditional follow-up branch -> post-guard result
core_pipeline = (
    analysis
    | RunnablePassthrough.assign(follow_up=followup_branch)
    | RunnableLambda(build_result)
)

# Branch 1: short-circuit invalid/spam inputs before ANY LLM call
pre_guard_branch = RunnableBranch(
    (is_pre_blocked, RunnableLambda(pre_guard_blocked_response)),
    core_pipeline,
)

# Complete pipeline: pre-guard -> branch -> (parallel -> branch -> post-guard)
pipeline = RunnableLambda(preprocess_and_preguard) | pre_guard_branch

# Trace every step in Langfuse when keys are configured
tracer = (
    CallbackHandler()
    if os.environ.get("LANGFUSE_SECRET_KEY") and os.environ.get("LANGFUSE_PUBLIC_KEY")
    else None
)
if tracer:
    pipeline = pipeline.with_config(run_name="actionflow-pipeline", callbacks=[tracer])


def extract_actions(notes: str) -> dict:
    """Return ONLY the strict project-statement schema: {'actions': [...]}."""
    result = pipeline.invoke({"notes": notes})
    return {"actions": result["actions"]}
