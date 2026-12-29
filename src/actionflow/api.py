# FastAPI backend for ActionFlow
# Local run:  uv run uvicorn actionflow.api:api --reload
# Swagger UI: http://localhost:8000/docs
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from actionflow import config
from actionflow.pipeline import pipeline

api = FastAPI(
    title="ActionFlow",
    description="Converts unstructured meeting notes into grounded, structured action items.",
    version="0.1.0",
)


def verify_api_key(x_api_key: str | None = Header(default=None)):
    """Enforce X-API-Key header only when ACTIONFLOW_API_KEY is configured."""
    if config.API_KEY and x_api_key != config.API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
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


@api.get("/")
def root():
    return {
        "service": "ActionFlow",
        "status": "ok",
        "ui": "/ui",
        "docs": "/docs",
        "health": "/health",
    }


@api.get("/health")
def health():
    return {"status": "ok"}


@api.post(
    "/extract",
    response_model=ExtractResponse,
    dependencies=[Depends(verify_api_key)],
)
def extract(item: MeetingNotesRequest):
    """Extract ONLY the strict project-statement schema: {'actions': [...]}."""
    result = pipeline.invoke(
        {"notes": item.notes},
        config={"metadata": {"langfuse_tags": ["api", "extract"]}},
    )
    return {"actions": result["actions"]}


@api.post(
    "/analyze",
    response_model=AnalyzeResponse,
    dependencies=[Depends(verify_api_key)],
)
def analyze(item: MeetingNotesRequest):
    """Run the full pipeline and return actions, summary, follow-up, route, and guardrail flags."""
    return pipeline.invoke(
        {"notes": item.notes},
        config={"metadata": {"langfuse_tags": ["api", "analyze"]}},
    )


@api.post(
    "/batch",
    response_model=list[AnalyzeResponse],
    dependencies=[Depends(verify_api_key)],
)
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
