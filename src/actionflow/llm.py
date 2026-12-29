# Model setup with automatic fallback to a secondary Gemini model
from langchain.chat_models import init_chat_model

from actionflow import cache  # noqa: F401  (turns on Redis cache when configured)
from actionflow import config

# RATE LIMITER for Gemini free tier (off by default).
# Remove "# " from the 2 lines marked [rate limit] when running large batches.
gemini_options = {"max_retries": config.MAX_RETRIES}
# from langchain_core.rate_limiters import InMemoryRateLimiter  # [rate limit]
# gemini_options["rate_limiter"] = InMemoryRateLimiter(requests_per_second=14 / 60, max_bucket_size=1)  # [rate limit]

main_model = init_chat_model(config.MAIN_MODEL, **gemini_options)
fallback_model = init_chat_model(config.FALLBACK_MODEL, **gemini_options)

# If the main model fails (rate limit, timeout, outage), LangChain tries fallback_model
llm = main_model.with_fallbacks([fallback_model])
