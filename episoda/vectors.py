"""Pure-stdlib Episode embedding storage and centered-cosine similarity."""
from __future__ import annotations

import hashlib
import math
import struct
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

from .episode import parse_anchors

EMBED_MODEL = "intfloat/multilingual-e5-small"
EMBED_DIM = 384


def _field(ep: Any, name: str, default: str = "") -> str:
    if isinstance(ep, Mapping):
        value = ep.get(name, default)
    else:
        value = getattr(ep, name, default)
    return default if value is None else str(value)


def _tags(ep: Any) -> str:
    if isinstance(ep, Mapping):
        value = ep.get("tags", "")
    else:
        value = getattr(ep, "tags", "")
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, Iterable):
        return ",".join(str(tag) for tag in value)
    return str(value)


def _anchors(ep: Any) -> str:
    raw = ep.get("anchors", "") if isinstance(ep, Mapping) else getattr(ep, "anchors", ())
    parsed = parse_anchors(raw)
    return ",".join(parsed) if parsed else ""


def episode_text(ep: Any) -> str:
    """Canonical embedding text for an Episode (dict row or dataclass)."""
    base = "\n".join(
        (
            _field(ep, "title"),
            _field(ep, "narrative_summary"),
            _field(ep, "body"),
            _tags(ep),
        )
    )
    extra = _anchors(ep)
    return f"{base}\n{extra}" if extra else base


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pack_vector(vec: Iterable[float]) -> bytes:
    values = [float(x) for x in vec]
    return struct.pack(f"<{len(values)}f", *values)


def unpack_vector(blob: bytes) -> list[float]:
    if not blob:
        return []
    if len(blob) % 4 != 0:
        raise ValueError(f"vector blob length {len(blob)} is not a multiple of 4")
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob))


def normalize(vec: Iterable[float]) -> list[float]:
    values = [float(x) for x in vec]
    norm = math.sqrt(sum(x * x for x in values))
    if norm == 0.0:
        return [0.0 for _ in values]
    return [x / norm for x in values]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"vector dimensions differ: {len(a)} != {len(b)}")
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        norm_a += fx * fx
        norm_b += fy * fy
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    score = dot / math.sqrt(norm_a * norm_b)
    return max(-1.0, min(1.0, score))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_embedding(
    conn: Any,
    episode_id: str,
    vec: Iterable[float],
    *,
    model: str = EMBED_MODEL,
    text_hash: str = "",
    now: str | None = None,
) -> None:
    values = [float(x) for x in vec]
    conn.execute(
        "INSERT OR REPLACE INTO episode_embeddings"
        " (episode_id, model, dim, vector, text_hash, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            str(episode_id),
            str(model),
            len(values),
            pack_vector(values),
            str(text_hash or ""),
            str(now) if now is not None else _now_iso(),
        ),
    )


def load_embeddings(conn: Any, *, model: str = EMBED_MODEL) -> dict[str, list[float]]:
    rows = conn.execute(
        "SELECT episode_id, vector FROM episode_embeddings WHERE model=?",
        (str(model),),
    ).fetchall()
    return {str(row[0]): unpack_vector(bytes(row[1])) for row in rows}


def center_corpus(vectors: Mapping[str, Any]) -> tuple[dict[str, list[float]], list[float]]:
    """Mean-center and L2-normalize a corpus; return ``(centered, mean)``."""
    if not vectors:
        return {}, []
    try:
        dims = {len(vec) for vec in vectors.values()}
    except TypeError:
        return {}, []
    if len(dims) != 1:
        return {}, []
    dim = dims.pop()
    if not dim:
        return {}, []
    count = len(vectors)
    mean = [0.0] * dim
    for vec in vectors.values():
        for index, value in enumerate(vec):
            mean[index] += float(value)
    mean = [value / count for value in mean]
    centered: dict[str, list[float]] = {}
    for episode_id, vec in vectors.items():
        centered[str(episode_id)] = normalize(
            [float(value) - mean[index] for index, value in enumerate(vec)]
        )
    return centered, mean


def center_query(query: Any, mean: Sequence[float]) -> list[float]:
    """Project one query vector into a mean-centered corpus space."""
    if not mean:
        return normalize(query)
    if len(query) != len(mean):
        raise ValueError(
            f"query dimension {len(query)} does not match corpus mean {len(mean)}"
        )
    return normalize(
        [float(value) - mean[index] for index, value in enumerate(query)]
    )


def top_neighbors(
    query: Any,
    vectors: Mapping[str, Sequence[float]],
    *,
    k: int = 8,
    min_score: float = 0.75,
    exclude: Iterable[str] = (),
) -> list[tuple[str, float]]:
    if k <= 0:
        return []
    base = vectors[query] if isinstance(query, str) else query
    excluded = {str(item) for item in exclude}
    scored: list[tuple[str, float]] = []
    for episode_id, vec in vectors.items():
        key = str(episode_id)
        if key in excluded:
            continue
        score = cosine(base, vec)
        if score >= min_score:
            scored.append((key, score))
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:k]
