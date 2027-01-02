# ActionFlow

Turns unstructured meeting notes into **grounded, structured action items** using LangChain Runnables (`RunnableParallel`, `RunnableBranch`), 3-layer guardrails, Redis caching, and Langfuse observability.

- **Live Demo:** https://actionflow-ycaw.onrender.com/
- **API Docs (Swagger):** https://actionflow-ycaw.onrender.com/docs
- **Health Check:** https://actionflow-ycaw.onrender.com/health
- **Frontend:** Gradio (`/`)
- **Backend:** FastAPI (`/health`, `/extract`, `/analyze`, `/batch`, `/docs`)

## Problem Statement

Meeting notes are usually written in free-form text, making it difficult to identify actionable tasks, responsible individuals, and deadlines. Important actions are often buried in long discussions, changed mid-meeting, or written without explicit owners or due dates. The objective is to convert unstructured notes into clearly defined structured tasks while ensuring no missing details are guessed or fabricated.

## Project Objectives

- Extract every actionable task with `task`, `owner`, `deadline`, and deterministic `priority` (`High`, `Medium`, `Low`).
- Never fabricate missing owners or deadlines — normalize unknown or vague values to `not_available`.
- Handle mid-meeting corrections, mixed English/Hinglish text, and non-actionable notes cleanly.
- Protect the pipeline with 3-layer guardrails (secret redaction, PII detection, prompt-injection blocking, and output grounding).
- Implement production engineering practices: parallel & conditional LCEL Runnables, Redis caching, Langfuse prompt management, tracing, and automated evaluation.

## Technologies & Tools Used

- **LLM & Orchestration:** Google Gemini (`gemini-3.5-flash-lite` primary, `gemini-3.1-flash-lite` fallback), LangChain (`RunnableParallel`, `RunnableBranch`, `RunnableLambda`, `RunnablePassthrough`, `with_fallbacks`)
- **Backend & Frontend:** FastAPI, Uvicorn, Gradio 6, Pydantic
- **Observability & Evaluation:** Langfuse (8 runtime-managed prompts, `CallbackHandler` tracing, 6 dedicated 1:1 datasets from 32 golden cases, 13 server-side code evaluators)
- **Caching:** Redis 8 / Redis Stack JSON cache (`langchain-redis`, 24-hour TTL)
- **Tooling & Deployment:** Python 3.11+, `uv`, Render (`render.yaml`)

## Output Schema

`POST /extract` returns the strict project schema:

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

Priority rules (enforced deterministically in `src/actionflow/result.py`):
- **High**: specific deadline or explicitly urgent
- **Medium**: no deadline, but has an owner
- **Low**: explicitly non-urgent/optional, or missing both deadline and owner

`POST /analyze` returns the same `actions` list plus `status`, `route`, `summary`, `meeting_type`, `topics`, `follow_up`, `flags`, `needs_human_check`, `blocked`, and `action_count`.

## Pipeline Flow

```mermaid
flowchart LR
    A["Meeting Notes"] --> B["Layer 1: Pre-Guard (RunnableLambda)"]
    B --> C{"Blocked? (RunnableBranch)"}
    C -- Yes --> D["Blocked Response (0 LLM calls)"]
    C -- No --> E["Parallel Analysis (RunnableParallel)"]
    E --> F["Follow-up Router (RunnableBranch)"]
    F --> G["Layer 3: Post-Guard & Result Builder (RunnableLambda)"]
```

- `RunnableParallel` runs 5 LLM chains concurrently: `guard`, `actions_result`, `meeting_type`, `topics`, and `summary`.
- `RunnableBranch` short-circuits invalid/spam inputs before any LLM call, and routes post-analysis between `injection_hold`, `safety_hold`, `non_actionable`, `urgent_followup`, `clarification_followup`, and `standard_followup`.

## Key Features & Implementation Details

### 1. Observability & Evaluation (Langfuse)
- **8 Langfuse-managed prompts** (including the LLM guardrail): `extract_actions`, `meeting_type`, `topics`, `summary`, `urgent_followup`, `clarification_followup`, `standard_followup`, and `guard` (prefixed `actionflow-` with the `production` label). Prompts are fetched **at runtime** (`cache_ttl_seconds=10`), so editing a prompt's `production` label in Langfuse takes effect on the next run with no restart or code change. Local fallbacks keep the app running if Langfuse is unreachable.
- **Tracing:** Every pipeline run is traced via `langfuse.langchain.CallbackHandler` with latency, token usage, and source tags (`api`, `gradio`, `eval`, `experiment`).
- **Evaluation:** `data/golden_notes.jsonl` contains **32 labelled cases** (clear tasks, mid-meeting corrections, deadline changes, missing owners/deadlines, optional/low-priority tasks, past events, Hinglish, non-actionable small talk, prompt injections, secret redaction, PII, safety/legal risks, spam, and short input).
  - `scripts/upload_dataset.py` refreshes **6 dedicated 1:1 Langfuse datasets** together with a fresh unseen-first stratified sample: `actionflow-meeting_type`, `actionflow-topics`, `actionflow-summary`, `actionflow-extract_actions`, `actionflow-guard`, and `actionflow-pipeline` — each item's `expected_output` matches that prompt/mode's exact output shape.
  - `scripts/setup_langfuse_evaluators.py` deploys **13 Python code evaluators** (including a unified binary `test_pass` score plus `meeting_type_match`, `topics_match`, `topics_pass`, `summary_similarity`, `summary_pass`, `blocked_match`, `route_match`, `flags_recall`, `action_count_match`, `owner_accuracy`, `deadline_accuracy`, and `priority_accuracy`) mapped deterministically per dataset (`datasetId -> mode`) with zero cross-scoring.
  - **Iterative prompt improvement:** Using this eval loop, upgrading `actionflow-meeting_type` from **v1 to v2** (clarifying optional/credential-rotation tasks, `standup`, `client`, `review`, and injection-only cases) raised accuracy from **75% (12/16)** to **97% (31/32)** across all 32 golden cases.

### 2. Caching (Redis)
- Uses `langchain_redis.RedisCache` backed by Redis 8 / Redis Stack (JSON support).
- Auto-disables cleanly when `REDIS_URL` is unset or unreachable.
- Cache TTL is 24 hours (`CACHE_SECONDS` in `src/actionflow/config.py`). Identical prompts are served from Redis without calling Gemini again.

### 3. Guardrails (3 Layers)

| Layer | Check | Flag | Action |
|---|---|---|---|
| **Layer 1: Pre-Guard** (`guard.py`, 0 LLM calls) | Length `< 5` or `> 10000` chars | `input_too_short` / `input_too_long` | Hard block before any LLM call |
| | 30+ repeated alphanumeric characters (ignores dividers like `---` / `===` / `___`) | `spam_or_noise` | Hard block before any LLM call |
| | API keys, bearer tokens, `password=`/`api_key=`/`otp=` | `secrets_redacted` | Redacted with `[REDACTED_*]` before sending to Gemini |
| | Email, phone number, card number | `personal_data` | Flagged for human review |
| | Prompt-injection regexes (ignore/forget/override/bypass/`<system>`) | `suspected_injection` | Flagged and routed to `injection_hold` |
| **Layer 2: LLM Guard** (`guard.py`, structured `GuardResult`) | Instruction hijack / JSON override | `prompt_injection` | Routed to `injection_hold` (no tasks returned) |
| | Credentials/tokens/OTPs missed by regex | `secrets_or_credentials` | Flagged and routed to `urgent_followup` |
| | Sensitive PII (addresses, IDs, emails, phones) | `personal_data` | Flagged for human review |
| | Harassment, threats, illegal requests | `abusive_or_harmful` | Routed to `safety_hold` (held for review) |
| | Legal, compliance, security, or safety hazards | `safety_or_legal_risk` | Flagged and routed to `urgent_followup` |
| | Contradictions, mid-meeting corrections, vague details | `fabrication_risk` | Flagged for human check / clarification |
| | Small talk, gibberish, or unrelated text | `is_actionable=false` | Routed to `non_actionable` |
| **Layer 3: Post-Guard** (`result.py`, deterministic) | Owner not present in source notes | `ungrounded_owner_removed` | Reset to `not_available` |
| | Deadline not present in source notes (with synonym support) | `ungrounded_deadline_removed` | Reset to `not_available` |
| | Missing-value normalization & priority enforcement | — | Guarantees `not_available` and exact High/Medium/Low rules |
| | Deduplication & output secret scrubbing | — | Removes duplicates and scrubs secrets from all fields |

### 4. Interactive Gradio UI & FastAPI Backend
- Gradio 6 frontend at `/` with two-column layout, light/dark theme, example chips, task cards, summary & copyable follow-up message, dataframe view, and JSON/guardrails inspector.
- FastAPI backend exposing `POST /extract`, `POST /analyze`, `POST /batch` (up to 10 items, `max_concurrency=2`), `GET /health` (`status`, `cache_enabled`, `langfuse_enabled`), and Swagger docs at `/docs`.

## Project Layout

```
ActionFlow/
├── main.py                           # Combined FastAPI + Gradio (/) ASGI entrypoint
├── src/actionflow/                   # Core package (config, cache, llm, prompts, guard, analysis, followups, routing, result, pipeline, experiment_runner, api, ui)
├── scripts/                          # upload_prompts.py, upload_dataset.py, setup_langfuse_evaluators.py, evaluate.py
├── data/golden_notes.jsonl           # 32 labelled golden evaluation cases
├── notebooks/                        # actionflow.ipynb step-by-step walkthrough
├── render.yaml                       # Render Blueprint (FastAPI + Gradio)
├── requirements.txt                  # Python dependencies
└── pyproject.toml                    # uv / package metadata
```

## Installation & Execution

1. **Install dependencies** (Python 3.11+ and [uv](https://docs.astral.sh/uv/)):
   ```bash
   uv sync
   ```

2. **Configure `.env`** (copy from `.env.example`; only `GEMINI_API_KEY` is required):
   ```env
   GEMINI_API_KEY=
   LANGFUSE_PUBLIC_KEY=
   LANGFUSE_SECRET_KEY=
   LANGFUSE_BASE_URL=
   REDIS_URL=
   ```

3. **Run the app:**
   ```bash
   uv run uvicorn main:app --reload --port 8080
   ```
   - Gradio UI: http://127.0.0.1:8080/
   - Swagger Docs: http://127.0.0.1:8080/docs
   - Health check: http://127.0.0.1:8080/health (reports `cache_enabled` and `langfuse_enabled`)

4. **Langfuse setup & evaluation:**
   ```bash
   uv run python scripts/upload_prompts.py            # Seed prompts once (re-running creates new versions)
   uv run python scripts/upload_dataset.py 16         # Refresh all 6 1:1 datasets (use 32 for all cases)
   uv run python scripts/setup_langfuse_evaluators.py # Deploy 13 mode-aware evaluators + per-dataset rules
   uv run python scripts/evaluate.py 8                # Run pipeline experiment on actionflow-pipeline
   ```

   *(Never commit `.env`, API keys, or private credentials. Use `.env.example` as a template.)*

## Deployment

ActionFlow is deployed on **Render** using [`render.yaml`](render.yaml) at **https://actionflow-ycaw.onrender.com/**:

- **Runtime:** `Python 3` (`PYTHON_VERSION=3.11.11`, `PYTHONPATH=src`)
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health`
- **Environment Variables:** `GEMINI_API_KEY` (required), plus `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`, and `REDIS_URL`.

## Demo

- **GitHub Repository:** https://github.com/arnav-jain-official/ActionFlow
- **Live app:** https://actionflow-ycaw.onrender.com/
- **Swagger docs:** https://actionflow-ycaw.onrender.com/docs
- **Health check:** https://actionflow-ycaw.onrender.com/health
