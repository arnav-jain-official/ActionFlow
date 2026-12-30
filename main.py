# Combined ASGI entrypoint: mounts Gradio (/) onto FastAPI (/health, /extract, /analyze, /batch, /docs)
# Run:  uv run uvicorn main:app --reload --port 8080
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import gradio as gr  # noqa: E402

from actionflow.api import api  # noqa: E402
from actionflow.ui import build_ui  # noqa: E402

app = gr.mount_gradio_app(api, build_ui(), path="/")
