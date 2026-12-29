# ActionFlow

ActionFlow turns unstructured meeting notes into **grounded, structured action items** with a priority level, follow-up message, 3-layer guardrails, Redis caching, and Langfuse observability.

## Output Schema

Strict schema (`POST /extract`):

```json
{
  "actions": [
    {
      "task": "string",
      "owner": "string | not_available",
      "deadline": "string | not_available",
      "priority": "High | Medium | Low"
    }
  ]
}
```

Priority rules:
- **High**: has a specific deadline or is explicitly urgent
- **Medium**: no deadline, but has an owner
- **Low**: explicitly non-urgent/optional, or missing both deadline and owner

## Pipeline Flow (LangChain Runnables)

```mermaid
flowchart LR
    A["Meeting Notes"] --> B["Layer 1: Pre-Guard (RunnableLambda)"]
    B --> C{"Blocked? (RunnableBranch)"}
    C -- Yes --> D["Blocked Response (0 LLM calls)"]
    C -- No --> E["Parallel Analysis (RunnableParallel)"]
    E --> F["Follow-up Router (RunnableBranch)"]
    F --> G["Layer 3: Post-Guard & Schema Builder (RunnableLambda)"]
```

| File | What it does |
|---|---|
| `src/actionflow/config.py` | Loads `.env` and app settings |
| `src/actionflow/cache.py` | Optional Redis 8 prompt cache (auto-disables if unset/unreachable) |
| `src/actionflow/llm.py` | Gemini primary + fallback model (`with_fallbacks`) |
| `src/actionflow/prompts.py` | Langfuse-managed prompts with local backups |
| `src/actionflow/guard.py` | Layer 1 regex pre-guard (secret redaction, PII, injection) + Layer 2 structured LLM guard |
| `src/actionflow/analysis.py` | `RunnableParallel` running guard, action extraction, meeting type, topics, and summary |
| `src/actionflow/followups.py` | Follow-up LLM chains + zero-LLM hold/blocked handlers |
| `src/actionflow/routing.py` | `RunnableBranch` routing between hold, non-actionable, urgent, clarification, and standard flows |
| `src/actionflow/result.py` | Layer 3 grounding checks, priority enforcement, deduplication, and secret scrubbing |
| `src/actionflow/pipeline.py` | Full LCEL pipeline + Langfuse `CallbackHandler` tracing |
| `src/actionflow/api.py` | FastAPI backend (`/`, `/health`, `/extract`, `/analyze`, `/batch`) |
| `src/actionflow/ui.py` | Gradio frontend |
| `main.py` | Leapcell entrypoint mounting Gradio at `/ui` inside FastAPI |
| `data/golden_notes.jsonl` | 16 labelled golden cases (corrections, missing fields, priorities, Hinglish, guardrails) |
| `scripts/upload_prompts.py` | Seeds prompts into Langfuse once |
| `scripts/upload_dataset.py` | Uploads `golden_notes.jsonl` to a Langfuse dataset (`actionflow-golden`) |
| `scripts/evaluate.py` | Runs evals and logs 7 metrics to Langfuse traces |
| `notebooks/actionflow.ipynb` | Step-by-step walkthrough mirroring each module |

## Local Setup

1. Install dependencies (Python 3.11+):
   ```bash
   uv sync
   ```

2. Copy `.env.example` to `.env` and fill in `GEMINI_API_KEY` (other keys are optional):
   ```bash
   cp .env.example .env
   ```

3. Run the combined FastAPI + Gradio app locally:
   ```bash
   uv run uvicorn main:app --reload --port 8080
   ```
   - Gradio UI: http://localhost:8080/ui
   - Swagger API Docs: http://localhost:8080/docs
   - Health check: http://localhost:8080/health

4. Optional — seed prompts and golden dataset into Langfuse, and run evaluations:
   ```bash
   uv run python scripts/upload_prompts.py     # run once to create prompt versions
   uv run python scripts/upload_dataset.py     # uploads actionflow-golden dataset
   uv run python scripts/evaluate.py 8         # run 8 cases (omit 8 for all 16)
   ```
   When Langfuse keys are set, `evaluate.py` logs all 7 metrics (`blocked_match`, `route_match`, `flags_recall`, `action_count_match`, `owner_accuracy`, `deadline_accuracy`, `priority_accuracy`) directly onto each run's Langfuse trace.

   > For large eval runs on Gemini's free tier (15 calls/min), uncomment the 2 `[rate limit]` lines in `src/actionflow/llm.py`.

## Deploy on Render (Free Tier — No Credit Card)

Measured peak RSS locally at startup:
- **API-only (`actionflow.api:api`, recommended):** ~**170 MB** — comfortable headroom inside Render Free's 512 MB RAM.
- **API + Gradio (`main:app`):** ~**243 MB** — also fits at startup, though API-only builds and cold-starts faster.

### Option A: Render Blueprint (one click)
The repo includes [`render.yaml`](render.yaml) preconfigured for the lightweight API-only service. In Render, choose **New → Blueprint**, connect this repo, and fill in `GEMINI_API_KEY` (and optional Langfuse/Redis/API-key vars).

### Option B: Manual Web Service
- **Runtime:** `Python 3`
- **Instance Type:** `Free`
- **Build Command:** `pip install -r requirements-api.txt` *(use `pip install -r requirements.txt` if you also want `/ui`)*
- **Start Command:** `uvicorn actionflow.api:api --host 0.0.0.0 --port $PORT` *(use `uvicorn main:app --host 0.0.0.0 --port $PORT` if you also want `/ui`)*
- **Health Check Path:** `/health`
- **Environment Variables:**
  - `PYTHON_VERSION` = `3.11.11`
  - `PYTHONPATH` = `src`
  - `GEMINI_API_KEY` (required)
  - `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` (optional)
  - `REDIS_URL` (optional — Redis 8 / Redis Stack URL with JSON support)
  - `ACTIONFLOW_API_KEY` (optional — enforces `X-API-Key` on `/extract`, `/analyze`, `/batch`)
  - `UI_PASSWORD` (optional — only needed when serving `/ui` via `main:app`)

> Note: Render Free sleeps after 15 minutes of inactivity (~50s cold start on the next request).

## Security Reminders

- Never commit `.env` or real API keys.
- Set `ACTIONFLOW_API_KEY` and/or `UI_PASSWORD` before sharing a public URL so others cannot consume your Gemini quota.
