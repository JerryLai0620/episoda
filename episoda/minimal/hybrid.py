"""Hybrid recall: parallel FTS5 + centered cosine + 1-hop typed links with RRF."""
from __future__ import annotations

import inspect
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from .. import links as link_layer
from ..vectors import center_corpus, center_query, cosine, load_embeddings
from .contracts import Evidence
from .recall import DECAY_FLOOR, DECAY_HALF_LIFE_DAYS, FTS_TOP_K, SEMANTIC_FLOOR, recall

FTS_PREFETCH = 40
SEMANTIC_PREFETCH = 40
LINK_SEEDS = 3


def prepare_vectors(store: Any) -> tuple[dict[str, list[float]], list[float]]:
    try:
        raw = load_embeddings(store.conn)
    except Exception:  # noqa: BLE001
        return {}, []
    try:
        return center_corpus(raw)
    except (TypeError, ValueError, ZeroDivisionError):
        return {}, []


def semantic_ids(
    vectors: Mapping[str, Sequence[float]],
    query_vec: Sequence[float],
    *,
    floor: float = SEMANTIC_FLOOR,
    k: int = SEMANTIC_PREFETCH,
) -> list[tuple[str, float]]:
    if k <= 0 or not vectors or not query_vec:
        return []
    scored: list[tuple[str, float]] = []
    for episode_id, vec in vectors.items():
        try:
            score = cosine(query_vec, vec)
        except ValueError:
            continue
        if score >= floor:
            scored.append((str(episode_id), score))
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:k]


def linked_neighbours(
    store: Any,
    seeds: Iterable[str],
    *,
    hops: int = 1,
    max_extra: int = 3,
    min_score: float = 0.5,
) -> dict[str, float]:
    seed_ids = [str(seed) for seed in seeds if seed]
    if not seed_ids:
        return {}
    try:
        rows = link_layer.expand(
            store, seed_ids, hops=hops, max_extra=max_extra, min_score=min_score
        )
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, float] = {}
    for row in rows or ():
        episode_id = str((row or {}).get("episode_id") or "")
        if not episode_id:
            continue
        try:
            out[episode_id] = float(row.get("score") or 0.0)
        except (TypeError, ValueError):
            continue
    return out


def _candidates(
    store: Any,
    *,
    chat: str,
    limit: int,
    include_ids: Iterable[str] = (),
    include_unapproved: bool = False,
) -> list[dict]:
    kwargs = {"chat": chat, "limit": limit, "include_ids": list(include_ids)}
    try:
        accepts = "include_unapproved" in inspect.signature(store.recall_candidates).parameters
    except (TypeError, ValueError):
        accepts = False
    if accepts:
        kwargs["include_unapproved"] = include_unapproved
    return list(store.recall_candidates(**kwargs))


def _fts_ids(
    store: Any,
    query: str,
    *,
    chat: str = "",
    limit: int = FTS_PREFETCH,
    include_unapproved: bool = False,
) -> list[tuple[str, float]]:
    fts_fn = getattr(store, "fts_recall", None)
    if fts_fn is None or limit <= 0:
        return []
    try:
        return list(
            fts_fn(query, chat=chat, limit=limit, include_unapproved=include_unapproved)
        )
    except Exception:  # noqa: BLE001
        return []


def hybrid_recall(
    store: Any,
    query: str,
    *,
    chat: str = "",
    limit: int = 4,
    window: int = 200,
    query_vec: Sequence[float] | None = None,
    corpus: tuple[Mapping[str, Sequence[float]], Sequence[float]] | None = None,
    extra_rows: Iterable[Mapping[str, Any]] = (),
    fts_hits: Sequence[tuple[str, float]] | None = None,
    fts_k: int = FTS_TOP_K,
    fts_prefetch: int = FTS_PREFETCH,
    semantic_floor: float = SEMANTIC_FLOOR,
    semantic_k: int = 8,
    semantic_prefetch: int = SEMANTIC_PREFETCH,
    link_scores: Mapping[str, float] | None = None,
    rrf_k: int = 60,
    include_unapproved: bool = False,
    now: datetime | float | int | str | None = None,
    decay_half_life_days: float = DECAY_HALF_LIFE_DAYS,
    decay_floor: float = DECAY_FLOOR,
) -> list[Evidence]:
    """Parallel FTS5 + Dense Vector recall, 1-hop link expansion, and bounded decay."""
    text = str(query or "")
    fts_lane = (
        list(fts_hits)
        if fts_hits is not None
        else _fts_ids(
            store,
            text,
            chat=chat,
            limit=fts_prefetch,
            include_unapproved=include_unapproved,
        )
    )

    vectors: Mapping[str, Sequence[float]] = {}
    projected: list[float] | None = None
    prefetched: list[tuple[str, float]] = []
    if query_vec is not None:
        vectors, mean = corpus if corpus is not None else prepare_vectors(store)
        if vectors:
            projected = center_query(query_vec, mean)
            prefetched = semantic_ids(
                vectors, projected, floor=semantic_floor, k=semantic_prefetch
            )

    include_ids = list(
        dict.fromkeys(
            [episode_id for episode_id, _ in fts_lane]
            + [episode_id for episode_id, _ in prefetched]
        )
    )
    pool = list(
        _candidates(
            store,
            chat=chat,
            limit=window,
            include_ids=include_ids,
            include_unapproved=include_unapproved,
        )
    )
    pool.extend(dict(row) for row in extra_rows or ())

    if not fts_lane and projected is None:
        return recall(
            pool,
            text,
            limit=limit,
            link_scores=link_scores,
            rrf_k=rrf_k,
            now=now,
            decay_half_life_days=decay_half_life_days,
            decay_floor=decay_floor,
        )

    active_vectors = vectors if projected is not None else None
    if link_scores is None:
        seeds = [
            e.episode_id
            for e in recall(
                pool,
                text,
                limit=LINK_SEEDS,
                fts_hits=fts_lane,
                fts_k=fts_k,
                vectors=active_vectors,
                query_vec=projected,
                semantic_floor=semantic_floor,
                semantic_k=semantic_k,
                rrf_k=rrf_k,
                now=now,
                decay_half_life_days=decay_half_life_days,
                decay_floor=decay_floor,
            )
        ]
        link_scores = linked_neighbours(store, seeds)
    if link_scores:
        present_ids = {str(row.get("id") or "") for row in pool}
        missing_link_ids = [eid for eid in link_scores if str(eid) not in present_ids]
        if missing_link_ids:
            include_all = list(dict.fromkeys(include_ids + missing_link_ids))
            pool = list(
                _candidates(
                    store,
                    chat=chat,
                    limit=window,
                    include_ids=include_all,
                    include_unapproved=include_unapproved,
                )
            )
            pool.extend(dict(row) for row in extra_rows or ())
    return recall(
        pool,
        text,
        limit=limit,
        fts_hits=fts_lane,
        fts_k=fts_k,
        vectors=active_vectors,
        query_vec=projected,
        semantic_floor=semantic_floor,
        semantic_k=semantic_k,
        link_scores=link_scores,
        rrf_k=rrf_k,
        now=now,
        decay_half_life_days=decay_half_life_days,
        decay_floor=decay_floor,
    )
