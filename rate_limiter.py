import os
from fastapi import Request
from slowapi import Limiter
from dotenv import load_dotenv

load_dotenv()


REDIS_URL = os.getenv("REDIS_URL")

def get_user_key(request: Request):
    # Reads user_id saved by your JWT verification dependency
    user_id = getattr(request.state, "user_id", None)
    return f"user:{user_id}" if user_id else "anonymous"

def get_global_key(request: Request):
    # Constant key so every user shares one combined counter
    return "global"

# 1. Sliding Window Log — strict rolling window for expensive AI routes
sliding_limiter = Limiter(
    key_func=get_user_key,
    storage_uri=REDIS_URL,
    strategy="moving-window",
    key_prefix="qgen_sliding",
    in_memory_fallback_enabled=True,
)

# 2. Fixed Window — lightweight counter for normal routes
fixed_limiter = Limiter(
    key_func=get_user_key,
    storage_uri=REDIS_URL,
    strategy="fixed-window",
    key_prefix="qgen_fixed",
    in_memory_fallback_enabled=True,
)

# 3. App-wide global ceiling (Middleware only)
global_limiter = Limiter(
    key_func=get_global_key,
    storage_uri=REDIS_URL,
    strategy="sliding-window-counter",
    application_limits=["1000/minute"],
    key_prefix="qgen_app_global",
    in_memory_fallback_enabled=True,
)