# Configuration: loads environment variables and shared app settings
import os
from dotenv import load_dotenv

load_dotenv()

# Models, written as "provider:model name"
MAIN_MODEL = os.environ.get("MAIN_MODEL", "google_genai:gemini-3.5-flash-lite")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "google_genai:gemini-3.1-flash-lite")
MAX_RETRIES = 5

# Redis prompt cache (optional; skipped automatically if REDIS_URL is empty)
REDIS_URL = os.environ.get("REDIS_URL", "").strip()
CACHE_SECONDS = 24 * 60 * 60  # keep cached LLM answers for one day

# Guardrail limits
MIN_NOTE_LENGTH = 5
MAX_NOTE_LENGTH = 10000
MAX_ACTIONS = 50

# Optional deployment auth
API_KEY = os.environ.get("ACTIONFLOW_API_KEY", "").strip()
UI_PASSWORD = os.environ.get("UI_PASSWORD", "").strip()
