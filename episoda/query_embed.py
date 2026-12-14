"""Optional query-side embedding cache for hybrid recall."""
from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any

from .vectors import EMBED_MODEL

QUERY_PREFIX = "query: "
CACHE_SIZE = 512

_ENGINE: list[Any] = []
_ENGINE_MISSING = [False]
_EMBED_LOCK = threading.Lock()


def _engine() -> Any:
    if _ENGINE:
        return _ENGINE[0]
    if _ENGINE_MISSING[0]:
        return None
    try:
        from .local_embed import load_model

        engine = load_model(EMBED_MODEL)
    except Exception:  # noqa: BLE001
        engine = None
    if engine is None:
        _ENGINE_MISSING[0] = True
        return None
    _ENGINE.append(engine)
    return engine


def available() -> bool:
    return _engine() is not None


@lru_cache(maxsize=CACHE_SIZE)
def _embed_cached(text: str) -> tuple[float, ...] | None:
    engine = _engine()
    if engine is None:
        return None
    try:
        with _EMBED_LOCK:
            vectors = list(engine.embed([QUERY_PREFIX + text]))
    except Exception:  # noqa: BLE001
        return None
    if not vectors:
        return None
    return tuple(float(value) for value in vectors[0])


def query_vector(text: str) -> list[float] | None:
    key = " ".join(str(text or "").split()).strip()
    if not key:
        return None
    vector = _embed_cached(key)
    return list(vector) if vector else None


def reset() -> None:
    _ENGINE.clear()
    _ENGINE_MISSING[0] = False
    _embed_cached.cache_clear()
