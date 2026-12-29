# Leapcell entrypoint: mounts Gradio (/ui) onto FastAPI (/, /health, /extract, /analyze, /batch, /docs)
# Start command on Leapcell:  uvicorn main:app --host 0.0.0.0 --port 8080
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import gradio as gr  # noqa: E402

from actionflow import config  # noqa: E402
from actionflow.api import api  # noqa: E402
from actionflow.ui import build_ui  # noqa: E402

auth = ("admin", config.UI_PASSWORD) if config.UI_PASSWORD else None
app = gr.mount_gradio_app(api, build_ui(), path="/ui", auth=auth)
