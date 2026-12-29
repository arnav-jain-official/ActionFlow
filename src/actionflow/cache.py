# Prompt cache: identical prompts are answered from Redis instead of calling Gemini again
import redis
from langchain_core.globals import set_llm_cache
from langchain_redis import RedisCache

from actionflow import config

CACHE_ENABLED = False

# Skip quickly if REDIS_URL is not configured (avoids slow startup timeouts on Leapcell)
if not config.REDIS_URL:
    print("Redis cache is OFF (REDIS_URL not set)")
else:
    try:
        client = redis.from_url(config.REDIS_URL, socket_connect_timeout=3)
        # Requires Redis with JSON support (Redis 8 or Redis Stack)
        client.execute_command("JSON.GET", "actionflow:healthcheck")
        set_llm_cache(RedisCache(redis_client=client, ttl=config.CACHE_SECONDS))
        CACHE_ENABLED = True
        print("Redis cache is ON")
    except (redis.RedisError, ValueError, OSError) as error:
        print("Redis cache is OFF:", error)
