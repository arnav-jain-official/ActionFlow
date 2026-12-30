# FastAPI backend for ActionFlow
# Local run:  uv run uvicorn actionflow.api:api --reload
# Swagger UI: http://localhost:8000/docs
from typing import Literal

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from actionflow import cache, config, prompts
from actionflow.pipeline import pipeline

api = FastAPI(
    title="ActionFlow",
    description="Converts unstructured meeting notes into grounded, structured action items.",
    version="0.1.0",
)


class MeetingNotesRequest(BaseModel):
    notes: str = Field(min_length=1, max_length=config.MAX_NOTE_LENGTH)


class ActionItemOut(BaseModel):
    task: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    deadline: str = Field(min_length=1)
    priority: Literal["High", "Medium", "Low"]


class ExtractResponse(BaseModel):
    """Strict output schema matching the project statement."""
    actions: list[ActionItemOut]


class AnalyzeResponse(BaseModel):
    """Full pipeline response including routing, guardrails, summary, and follow-up."""
    actions: list[ActionItemOut]
    status: Literal["ok", "no_actions", "needs_review", "blocked", "held_for_review"]
    route: str
    summary: str
    meeting_type: str
    topics: list[str]
    follow_up: str
    flags: list[str]
    needs_human_check: bool
    blocked: bool
    action_count: int


@api.get("/health")
def health():
    return {
        "status": "ok",
        "cache_enabled": cache.CACHE_ENABLED,
        "langfuse_enabled": prompts.USE_LANGFUSE,
    }


@api.post("/extract", response_model=ExtractResponse)
def extract(item: MeetingNotesRequest):
    """Extract ONLY the strict project-statement schema: {'actions': [...]}."""
    result = pipeline.invoke(
        {"notes": item.notes},
        config={"metadata": {"langfuse_tags": ["api", "extract"]}},
    )
    return {"actions": result["actions"]}


@api.post("/analyze", response_model=AnalyzeResponse)
def analyze(item: MeetingNotesRequest):
    """Run the full pipeline and return actions, summary, follow-up, route, and guardrail flags."""
    return pipeline.invoke(
        {"notes": item.notes},
        config={"metadata": {"langfuse_tags": ["api", "analyze"]}},
    )


@api.post("/batch", response_model=list[AnalyzeResponse])
def batch_analyze(items: list[MeetingNotesRequest]):
    """Process multiple meeting notes concurrently (capped to protect Gemini rate limits)."""
    if len(items) > 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Batch endpoint accepts at most 10 items per request.",
        )
    inputs = [{"notes": item.notes} for item in items]
    return pipeline.batch(
        inputs,
        config={"max_concurrency": 2, "metadata": {"langfuse_tags": ["api", "batch"]}},
    )
