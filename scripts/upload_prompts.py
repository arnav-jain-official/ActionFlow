# Run once to upload all ActionFlow prompts to Langfuse:
#   uv run python scripts/upload_prompts.py
from actionflow.prompts import upload_prompts

if __name__ == "__main__":
    upload_prompts()
