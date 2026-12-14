"""Optional lazy fastembed passage embedding support."""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from .vectors import EMBED_DIM, EMBED_MODEL, episode_text, save_embedding, text_hash


def load_model(model_name: str = EMBED_MODEL):
    try:
        from fastembed import TextEmbedding
    except ImportError:
        return None
    try:
        return TextEmbedding(model_name=model_name)
    except ValueError as exc:
        if model_name != EMBED_MODEL or "not supported" not in str(exc):
            raise
        from fastembed.common.model_description import ModelSource, PoolingType

        TextEmbedding.add_custom_model(
            model=EMBED_MODEL,
            pooling=PoolingType.MEAN,
            normalization=True,
            sources=ModelSource(hf=EMBED_MODEL),
            dim=EMBED_DIM,
            model_file="onnx/model.onnx",
        )
        return TextEmbedding(model_name=model_name)


def embed_texts(
    texts: Sequence[str],
    *,
    model: Any = None,
    model_name: str = EMBED_MODEL,
    batch_size: int = 16,
) -> list[list[float]] | None:
    if not texts:
        return []
    engine = model if model is not None else load_model(model_name)
    if engine is None:
        return None
    documents = ["passage: " + str(text) for text in texts]
    try:
        vectors = list(engine.embed(documents, batch_size=max(1, batch_size)))
    except TypeError:
        vectors = list(engine.embed(documents))
    return [[float(value) for value in vec] for vec in vectors]


def embed_missing(
    conn: Any,
    rows: Iterable[Any],
    *,
    model_name: str = EMBED_MODEL,
    limit: int | None = None,
    now: str | None = None,
    dry_run: bool = False,
    allowed: Iterable[str] | None = None,
) -> dict:
    gate = {str(i) for i in allowed} if allowed is not None else None
    deferred = 0
    pending: list[tuple[dict, str]] = []
    skipped = 0
    for row in rows:
        item = dict(row)
        episode_id = str(item.get("id") or "")
        if not episode_id:
            continue
        if gate is not None and episode_id not in gate:
            deferred += 1
            continue
        text = episode_text(item)
        digest = text_hash(text)
        prior = conn.execute(
            "SELECT model, text_hash FROM episode_embeddings WHERE episode_id=?",
            (episode_id,),
        ).fetchone()
        if prior is not None and str(prior[0]) == model_name and str(prior[1]) == digest:
            skipped += 1
            continue
        pending.append((item, digest))

    if limit is not None and int(limit) >= 0:
        pending = pending[: int(limit)]
    if not pending:
        return {"embedded": 0, "skipped": skipped, "deferred": deferred, "unavailable": False}
    if dry_run:
        return {
            "embedded": 0,
            "would_embed": len(pending),
            "skipped": skipped,
            "deferred": deferred,
            "unavailable": False,
        }

    engine = load_model(model_name)
    if engine is None:
        return {"embedded": 0, "skipped": skipped, "deferred": deferred, "unavailable": True}

    texts = [episode_text(item) for item, _ in pending]
    vectors = embed_texts(texts, model=engine, model_name=model_name)
    if vectors is None:
        return {"embedded": 0, "skipped": skipped, "deferred": deferred, "unavailable": True}

    for (item, digest), vec in zip(pending, vectors):
        save_embedding(conn, str(item["id"]), vec, model=model_name, text_hash=digest, now=now)
    return {"embedded": len(pending), "skipped": skipped, "deferred": deferred, "unavailable": False}
