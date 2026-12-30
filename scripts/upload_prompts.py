# Run once to upload all ActionFlow prompts to Langfuse:
#   uv run python scripts/upload_prompts.py
# Re-running creates new prompt versions with the "production" label.
from actionflow.prompts import upload_prompts

if __name__ == "__main__":
    upload_prompts()
