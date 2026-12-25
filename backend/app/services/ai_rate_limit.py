"""Thread-safe in-memory per-user sliding-window rate limiter for AI endpoints."""
from collections import deque
import threading
import time
from typing import Deque, Dict, Tuple

from fastapi import HTTPException

from app.config import settings

_WINDOW_SECONDS = 3600.0
_lock = threading.Lock()
_hits: Dict[Tuple[str, str], Deque[float]] = {}


def check_ai_rate_limit(user_id: str, *, bucket: str = "general") -> None:
    limit = settings.AI_VOICE_RATE_LIMIT_PER_HOUR if bucket == "voice" else settings.AI_RATE_LIMIT_PER_HOUR
    if limit <= 0:
        return
    now = time.monotonic()
    cutoff = now - _WINDOW_SECONDS
    key = (bucket, str(user_id))
    with _lock:
        dq = _hits.setdefault(key, deque())
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= limit:
            retry_after = max(1, int(_WINDOW_SECONDS - (now - dq[0])))
            raise HTTPException(
                status_code=429,
                detail=f"Překročen hodinový limit AI požadavků ({limit}/h). Zkuste to později.",
                headers={"Retry-After": str(retry_after)},
            )
        dq.append(now)


def reset_ai_rate_limits() -> None:
    with _lock:
        _hits.clear()
