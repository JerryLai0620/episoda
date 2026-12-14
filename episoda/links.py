"""Deterministic Episode linker (stdlib-only, append-only typed edges)."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import ExitStack, contextmanager
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from .config import TZ
from .situations import normalise_situation_class

try:  # pragma: no cover
    from . import vectors as _vectors
except Exception:  # noqa: BLE001
    _vectors = None

LINKER_ACTOR = "linker:v1"
SEMANTIC_ACTOR = "linker:semantic-v1"
SEMANTIC_MIN = 0.55

WEAK_TAGS = frozenset({
    "episode", "image", "voice", "video", "text", "audio",
    "split", "memory", "identity", "continuity", "owner", "episoda",
    "from-draft", "reviewed", "draft", "auto-summary", "bulk-summary",
})
DATE_TAG = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SEMANTIC_TOP_K = 4
ENTITY_MIN = 0.5
ENTITY_TOP_K = 8
ENTITY_DF_FLOOR = 3
ENTITY_DF_RATIO = 0.03
SAME_THREAD_DEFAULT_SECONDS = 0
SAME_THREAD_MAX_SECONDS = 6 * 3600
SHARED_TAG_MIN = 0.7
TITLE_MIN_SCORE = 0.50

_CONTAINER_TAGS = frozenset({
    "conversation", "block", "dm", "group", "curated", "live",
})

_CJK = r"\u3400-\u4dbf\u4e00-\u9fff"
_CJK_RUN = re.compile(f"[{_CJK}]{{2,}}")
_PHONE = re.compile(r"(?<![\w@])\+?\d[\d\s()\-]{5,}\d(?![\w@])")
_DATE_TEXT = re.compile(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}")
_SIZE_TOKEN = re.compile(r"^\d+(?:mb|kb|gb|tb|ms|s|px|kg|cm|mm)$", re.IGNORECASE)
_HEX_TOKEN = re.compile(r"^[0-9a-f]{8,}$")
_HEXISH_TOKEN = re.compile(r"^[0-9a-f][0-9a-f\-]{7,}$")
_TEMPLATE_TITLE = re.compile(r"^(?:dm|group|群組?)\s*[·:：]", re.IGNORECASE)
_MODEL_PAIR = re.compile(r"\b([A-Za-z][A-Za-z0-9]{0,15})[\s\-]?(\d{1,4}[A-Za-z]?)\b")
_ALNUM_TOKEN = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9_\-/]{1,31}\b")
_CAMEL_WORD = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b")
_CAP_WORD = re.compile(r"\b[A-Z][a-z]{2,15}\b")
_ALLCAPS_WORD = re.compile(r"\b[A-Z]{2,8}\b")
_QUOTES = (
    re.compile(r"「([^」\n]{2,24})」"),
    re.compile(r"『([^』\n]{2,24})』"),
    re.compile(r"“([^”\n]{2,24})”"),
    re.compile(r"\"([^\"\n]{2,24})\""),
    re.compile(r"'([^'\n]{2,24})'"),
)

_ASCII_STOP = {
    "the", "and", "but", "for", "with", "from", "this", "that", "these",
    "those", "you", "your", "our", "their", "his", "her", "its", "they",
    "them", "then", "than", "when", "where", "what", "which", "while",
    "have", "has", "had", "was", "were", "will", "would", "could", "should",
    "can", "may", "must", "not", "yes", "ok", "okay", "just", "now", "today",
    "new", "old", "one", "two", "all", "any", "some", "more", "most", "very",
    "page", "line", "step", "part", "version", "ver", "example", "http",
    "https", "www", "com", "jpg", "png", "gif", "pdf", "txt", "json", "db",
    "id", "uid", "url", "uri", "api", "gpu", "cpu", "ram", "os", "app",
    "web", "dm", "group", "block", "live", "episode", "episodes", "test",
    "tests", "file", "files", "code", "true", "false", "none", "null",
    "phone", "users", "user", "msg", "message", "chat", "in", "out",
}

_CJK_SEPARATORS = set("嘅咗喺唔係有我你佢她就都而同呢嗎啦呀囉喇嘛啩喎咩乜把被將啲個佢")
_CJK_STOP = {
    "今日", "而家", "依家", "之前", "之後", "因為", "所以", "可以", "應該",
    "需要", "已經", "其實", "或者", "如果", "但係", "不過", "咁樣", "呢個",
    "嗰個", "一個", "兩個", "三個", "啲嘢", "嘅嘢", "做嘢", "問題", "時間",
    "工作", "內容", "對話", "記錄", "全部", "一樣", "自己", "大家", "發現",
}
_NAME_CUE = re.compile(f"叫(?:做)?([{_CJK}]{{2,4}})")
_NAME_TITLE = re.compile(f"([{_CJK}]{{2,4}})(?:先生|小姐|老師|醫生|老闆|同學|哥|姐|太)")
_DATE_LIKE = re.compile(r"^\d{4}[-/]\d{1,2}")


def is_container_episode(row: Any) -> bool:
    return bool(_TEMPLATE_TITLE.match(str(_get(row, "title") or "").strip()))


def _get(row: Any, key: str, default: str = "") -> str:
    if isinstance(row, Mapping):
        value = row.get(key, default)
    else:
        try:
            value = row[key]
        except (KeyError, IndexError, TypeError):
            value = default
    return default if value is None else str(value)


def _episode_id(row: Any) -> str:
    return _get(row, "id").strip()


def _parse_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt


def _as_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    return _parse_ts(value)


def _tags(row: Any) -> set[str]:
    raw = _get(row, "tags")
    tags: set[str] = set()
    for part in raw.replace(";", ",").split(","):
        token = part.strip().lower()
        if token and token not in _CONTAINER_TAGS:
            tags.add(token)
    return tags


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _title_tokens(title: str) -> set[str]:
    text = title.lower()
    tokens = set(re.findall(r"[a-z0-9]+", text))
    for run in re.findall(f"[{_CJK}]+", text):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.update(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


def _title_similarity(a: str, b: str) -> float:
    return _jaccard(_title_tokens(a), _title_tokens(b))


def _add(entities: set[str], kind: str, value: str) -> None:
    value = " ".join(value.split()).strip().lower()
    if value:
        entities.add(f"{kind}:{value}")


def _cjk_entities(text: str, entities: set[str]) -> None:
    runs = Counter(_CJK_RUN.findall(text))
    for run, count in runs.items():
        if count < 2 or not 2 <= len(run) <= 4:
            continue
        if run in _CJK_STOP or (set(run) & _CJK_SEPARATORS):
            continue
        _add(entities, "name", run)
    for pattern in (_NAME_CUE, _NAME_TITLE):
        for match in pattern.finditer(text):
            name = match.group(1)
            if name not in _CJK_STOP and not (set(name) & _CJK_SEPARATORS):
                _add(entities, "name", name)


def extract_entities(row: Any) -> set[str]:
    text = "\n".join(_get(row, key) for key in ("title", "body"))
    entities: set[str] = set()

    for match in _PHONE.finditer(text):
        start, end = match.span()
        if (end < len(text) and text[end] == "@") or (start > 0 and text[start - 1] == "@"):
            continue
        raw = match.group(0).strip()
        if _DATE_TEXT.fullmatch(raw):
            continue
        digits = re.sub(r"\D", "", raw)
        if not 7 <= len(digits) <= 15:
            continue
        if (
            len(digits) == 8
            and digits[:2] in {"19", "20"}
            and 1 <= int(digits[4:6]) <= 12
            and 1 <= int(digits[6:8]) <= 31
        ):
            continue
        _add(entities, "phone", digits)

    for match in _MODEL_PAIR.finditer(text):
        brand = match.group(1)
        if not brand.isalpha() or brand.lower() in _ASCII_STOP:
            continue
        token = brand + match.group(2)
        if _DATE_LIKE.match(token) or _HEXISH_TOKEN.match(token) or "/" in token:
            continue
        _add(entities, "model", token)

    for match in _ALNUM_TOKEN.finditer(text):
        token = match.group(0)
        if len(token) < 3 or token.lower() in _ASCII_STOP:
            continue
        if _DATE_LIKE.match(token) or "/" in token:
            continue
        if _SIZE_TOKEN.match(token) or _HEX_TOKEN.match(token) or _HEXISH_TOKEN.match(token):
            continue
        if not (re.search(r"[A-Za-z]", token) and re.search(r"\d", token)):
            continue
        if len(re.findall(r"[A-Za-z]", token)) < 2:
            continue
        _add(entities, "model", token)

    for pattern in (_CAMEL_WORD, _CAP_WORD, _ALLCAPS_WORD):
        for match in pattern.finditer(text):
            token = match.group(0)
            if token.lower() in _ASCII_STOP:
                continue
            _add(entities, "name", token)

    for pattern in _QUOTES:
        for match in pattern.finditer(text):
            quoted = match.group(1).strip()
            if quoted and not re.fullmatch(r"[\W_]+", quoted):
                _add(entities, "quote", quoted)

    _cjk_entities(text, entities)
    return entities


def _round(value: float) -> float:
    return round(float(value), 4)


def _suggestion(to_id: str, relation: str, score: float, evidence: dict[str, Any]) -> dict[str, Any]:
    return {
        "to_episode_id": to_id,
        "relation": relation,
        "score": _round(score),
        "evidence": evidence,
    }


def _safe_cosine(a: Any, b: Any) -> float:
    if _vectors is None:
        return 0.0
    try:
        return float(_vectors.cosine(a, b))
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _centered_vectors(vectors: Mapping[str, Any]) -> dict[str, list[float]]:
    if _vectors is None:
        return {}
    try:
        return _vectors.center_corpus(vectors)[0]
    except (TypeError, ValueError, ZeroDivisionError):
        return {}


def centered_vectors(vectors: Mapping[str, Any]) -> dict[str, list[float]]:
    return _centered_vectors(vectors)


def entity_cap(corpus_size: int) -> int:
    return _entity_df_cap(corpus_size)


def _entity_df_cap(corpus_size: int) -> int:
    return max(ENTITY_DF_FLOOR, int(corpus_size * ENTITY_DF_RATIO))


def suggest_links(
    ep: Any,
    others: Iterable[Any],
    *,
    vectors: Mapping[str, Any] | None = None,
    now: Any = None,
    semantic_min: float = SEMANTIC_MIN,
    semantic_top_k: int = SEMANTIC_TOP_K,
    entity_min: float = ENTITY_MIN,
    entity_top_k: int = ENTITY_TOP_K,
    entity_df: Mapping[str, int] | None = None,
    corpus_size: int | None = None,
    entity_sets: Mapping[str, set[str]] | None = None,
    centered: Mapping[str, list[float]] | None = None,
) -> list[dict]:
    ep_id = _episode_id(ep)
    if not ep_id:
        return []
    others = list(others)
    clock = _as_dt(now)
    ep_ts = _parse_ts(_get(ep, "ts"))
    if clock is not None and ep_ts is not None and ep_ts > clock:
        return []

    ep_tags = _tags(ep)
    ep_class = _get(ep, "situation_class").strip()
    ep_chat = _get(ep, "chat").strip()
    ep_kind = _get(ep, "kind").strip()
    ep_title = _get(ep, "title")
    vectors = vectors or {}
    ep_vec = vectors.get(ep_id)
    if centered is None:
        centered = _centered_vectors(vectors)

    sets = entity_sets or {}
    ep_entities = sets.get(ep_id)
    if ep_entities is None:
        ep_entities = extract_entities(ep)

    df_cap: int | None = None
    allowed_entities: set[str] | None = None
    if entity_df is not None:
        size = corpus_size if corpus_size is not None else len(others) + 1
        df_cap = _entity_df_cap(max(1, int(size)))
        allowed_entities = {
            entity for entity in ep_entities if int(entity_df.get(entity, 0)) <= df_cap
        }

    semantic_hits: dict[str, dict[str, Any]] = {}
    if ep_vec is not None and centered and ep_id in centered:
        scored: list[tuple[float, float, str]] = []
        for other in others:
            other_id = _episode_id(other)
            if not other_id or other_id == ep_id or other_id not in centered:
                continue
            other_ts = _parse_ts(_get(other, "ts"))
            if clock is not None and other_ts is not None and other_ts > clock:
                continue
            raw = _safe_cosine(ep_vec, vectors.get(other_id))
            score = _safe_cosine(centered[ep_id], centered[other_id])
            scored.append((score, raw, other_id))
        scored.sort(key=lambda item: (-item[0], item[2]))
        limit = max(0, int(semantic_top_k))
        for rank, (score, raw, other_id) in enumerate(scored, 1):
            if rank > limit:
                break
            if score < semantic_min:
                continue
            semantic_hits[other_id] = _suggestion(
                other_id,
                "semantic",
                score,
                {"cosine_centered": _round(score), "cosine_raw": _round(raw), "rank": rank},
            )

    found: dict[tuple[str, str], dict[str, Any]] = {}
    same_thread_seconds = _same_thread_seconds()
    for other in others:
        other_id = _episode_id(other)
        if not other_id or other_id == ep_id:
            continue
        other_ts = _parse_ts(_get(other, "ts"))
        if clock is not None and other_ts is not None and other_ts > clock:
            continue

        if other_id in semantic_hits:
            found[(other_id, "semantic")] = semantic_hits[other_id]

        other_tags = _tags(other)
        shared = ep_tags & other_tags
        if shared:
            score = _jaccard(ep_tags, other_tags)
            if score > 0:
                found[(other_id, "shared_tag")] = _suggestion(
                    other_id,
                    "shared_tag",
                    score,
                    {
                        "tags": sorted(shared),
                        "from_class": ep_class,
                        "to_class": _get(other, "situation_class").strip(),
                    },
                )

        other_chat = _get(other, "chat").strip()
        if (
            same_thread_seconds > 0
            and ep_chat
            and ep_chat == other_chat
            and ep_ts is not None
            and other_ts is not None
        ):
            delta = abs((ep_ts - other_ts).total_seconds())
            if delta <= same_thread_seconds:
                score = 1.0 - delta / same_thread_seconds
                found[(other_id, "same_thread")] = _suggestion(
                    other_id,
                    "same_thread",
                    score,
                    {"hours_apart": _round(delta / 3600), "chat": ep_chat},
                )

        other_entities = sets.get(other_id)
        if other_entities is None:
            other_entities = extract_entities(other)
        shared_entities = ep_entities & other_entities
        if allowed_entities is not None:
            shared_entities &= allowed_entities
        if ep_entities and other_entities and shared_entities:
            score = len(shared_entities) / min(len(ep_entities), len(other_entities))
            if score >= entity_min:
                evidence = {"entities": sorted(shared_entities)[:8], "shared": len(shared_entities)}
                if df_cap is not None:
                    evidence["df_max"] = df_cap
                found[(other_id, "entity")] = _suggestion(other_id, "entity", score, evidence)

        other_kind = _get(other, "kind").strip()
        other_title = _get(other, "title")
        if (
            ep_kind
            and ep_kind == other_kind
            and ep_ts is not None
            and other_ts is not None
            and ep_ts > other_ts
            and not _TEMPLATE_TITLE.match(ep_title)
            and not _TEMPLATE_TITLE.match(other_title)
        ):
            score = _title_similarity(ep_title, other_title)
            if score >= TITLE_MIN_SCORE:
                found[(other_id, "supersedes")] = _suggestion(
                    other_id,
                    "supersedes",
                    score,
                    {"title_jaccard": _round(score), "kind": ep_kind},
                )

    entity_hits = [(key, item) for key, item in found.items() if item["relation"] == "entity"]
    entity_hits.sort(key=lambda pair: (-pair[1]["score"], pair[1]["to_episode_id"]))
    keep = {key for key, _item in entity_hits[: max(0, int(entity_top_k))]}
    for key in [key for key in found if found[key]["relation"] == "entity"]:
        if key not in keep:
            del found[key]

    return sorted(
        found.values(),
        key=lambda item: (-item["score"], item["relation"], item["to_episode_id"]),
    )


def _load_vectors(store: Any) -> dict[str, list[float]]:
    if _vectors is None:
        return {}
    loader = getattr(_vectors, "load_embeddings", None)
    if not callable(loader):
        return {}
    try:
        loaded = loader(store.conn)
    except Exception:  # noqa: BLE001
        return {}
    return loaded or {}


def _episode_rows(store: Any, limit: int | None) -> list[dict]:
    rows = [dict(row) for row in store.conn.execute("SELECT * FROM episodes")]
    rows.sort(
        key=lambda row: (
            _parse_ts(_get(row, "ts")) or datetime.min.replace(tzinfo=TZ),
            _episode_id(row),
        ),
        reverse=True,
    )
    forgotten = getattr(store, "forgotten_map", None)
    if callable(forgotten):
        hidden = set(forgotten([_episode_id(row) for row in rows]))
        rows = [row for row in rows if _episode_id(row) not in hidden]
    retracted = getattr(store, "retracted_ids", None)
    if callable(retracted):
        gone = retracted([_episode_id(row) for row in rows])
        rows = [row for row in rows if _episode_id(row) not in gone]
    if limit is not None:
        rows = rows[: max(0, int(limit))]
    return rows


def approved_episode_ids(store: Any) -> set[str]:
    rows = _episode_rows(store, None)
    ids = [str(_episode_id(row)) for row in rows]
    if not ids:
        return set()
    try:
        latest = store.latest_reviews(ids)
    except Exception:  # noqa: BLE001
        return set()
    return {
        str(key) for key, row in latest.items() if str(_get(row, "decision") or "") == "approved"
    }


def consolidatable_episode_ids(store: Any) -> set[str]:
    rows = _episode_rows(store, None)
    ids = [str(_episode_id(row)) for row in rows]
    if not ids:
        return set()
    try:
        latest = store.latest_reviews(ids)
    except Exception:  # noqa: BLE001
        return set()
    return {
        str(key)
        for key, row in latest.items()
        if str(_get(row, "decision") or "") in ("approved", "provisional")
    }


def needs_revision_episode_ids(store: Any) -> set[str]:
    ids = [str(_episode_id(row)) for row in _episode_rows(store, None)]
    if not ids:
        return set()
    try:
        latest = store.latest_reviews(ids)
    except Exception:  # noqa: BLE001
        return set()
    return {
        str(key)
        for key, row in latest.items()
        if str(_get(row, "decision") or "") == "needs_revision"
    }


def visible_episodes(store: Any, limit: int | None = None) -> list[dict]:
    return _episode_rows(store, limit)


def _existing_link_keys(store: Any) -> set[tuple[str, str, str]]:
    try:
        rows = store.conn.execute(
            "SELECT from_episode_id, to_episode_id, relation FROM episode_links"
        ).fetchall()
    except sqlite3.Error:
        return set()
    return {
        (str(row["from_episode_id"]), str(row["to_episode_id"]), str(row["relation"]))
        for row in rows
    }


@contextmanager
def _write_scope(store: Any):
    with ExitStack() as stack:
        lock = getattr(store, "write_lock", None)
        if callable(lock):
            stack.enter_context(lock())
        conn = getattr(store, "conn", None)
        transaction = getattr(store, "transaction", None)
        if callable(transaction) and not getattr(conn, "in_transaction", False):
            stack.enter_context(transaction())
        yield


def build_links(
    store: Any,
    *,
    limit: int | None = None,
    dry_run: bool = False,
    min_score: float = 0.0,
    semantic_min: float = SEMANTIC_MIN,
    semantic_top_k: int = SEMANTIC_TOP_K,
    entity_min: float = ENTITY_MIN,
    entity_top_k: int = ENTITY_TOP_K,
    created_by: str | None = None,
    allowed: set[str] | None = None,
    allow_unreviewed: bool = False,
    allow_needs_revision: bool = False,
    relations: set[str] | None = None,
) -> dict:
    rows = _episode_rows(store, limit)
    if allowed is not None:
        gate = allowed
    elif allow_unreviewed:
        gate = None
    else:
        gate = approved_episode_ids(store)
        if allow_needs_revision:
            gate = gate | needs_revision_episode_ids(store)
    approved = approved_episode_ids(store) if allow_needs_revision else None
    scanned_rows = len(rows)
    if gate is not None:
        rows = [row for row in rows if _episode_id(row) in gate]
    vectors = _load_vectors(store)
    if vectors:
        visible = {_episode_id(row) for row in rows}
        vectors = {key: value for key, value in vectors.items() if key in visible}
    centered = _centered_vectors(vectors)
    entity_sets = {_episode_id(row): extract_entities(row) for row in rows}
    entity_df: Counter[str] = Counter()
    for entities in entity_sets.values():
        entity_df.update(entities)
    existing = _existing_link_keys(store)
    threshold = float(min_score)
    corpus_size = len(rows)

    planned: list[dict[str, Any]] = []
    planned_keys: set[tuple[str, str, str]] = set()
    scanned = 0
    skipped = 0

    for index, ep in enumerate(rows):
        scanned += 1
        ep_id = _episode_id(ep)
        older = rows[index + 1 :]
        for item in suggest_links(
            ep,
            older,
            vectors=vectors,
            centered=centered,
            entity_df=entity_df,
            corpus_size=corpus_size,
            entity_sets=entity_sets,
            semantic_min=semantic_min,
            semantic_top_k=semantic_top_k,
            entity_min=entity_min,
            entity_top_k=entity_top_k,
        ):
            if relations is not None and item["relation"] not in relations:
                continue
            if item["score"] < threshold:
                continue
            key = (ep_id, item["to_episode_id"], item["relation"])
            if key in existing or key in planned_keys:
                skipped += 1
                continue
            planned_keys.add(key)
            planned.append({"from_episode_id": ep_id, **item})

    by_relation: dict[str, int] = {}
    inserted = 0
    if dry_run:
        inserted = len(planned)
        for item in planned:
            relation = item["relation"]
            by_relation[relation] = by_relation.get(relation, 0) + 1
    elif planned:
        with _write_scope(store):
            for item in planned:
                relation = item["relation"]
                actor = created_by or (SEMANTIC_ACTOR if relation == "semantic" else LINKER_ACTOR)
                score = item["score"]
                if approved is not None and (
                    item["from_episode_id"] not in approved
                    or item["to_episode_id"] not in approved
                ):
                    actor = "linker:unreviewed"
                    score = score * 0.6
                if store.insert_episode_link(
                    from_episode_id=item["from_episode_id"],
                    to_episode_id=item["to_episode_id"],
                    relation=relation,
                    score=score,
                    evidence=item["evidence"],
                    created_by=actor,
                ):
                    inserted += 1
                    by_relation[relation] = by_relation.get(relation, 0) + 1
                else:
                    skipped += 1

    return {
        "scanned": scanned,
        "inserted": inserted,
        "skipped": skipped,
        "deferred_unreviewed": scanned_rows - len(rows),
        "by_relation": dict(sorted(by_relation.items())),
    }


def _class_rank(seed_classes: set[str], row: dict | None) -> int:
    if not seed_classes:
        return 1
    klass = str((row or {}).get("situation_class") or "").strip()
    if not klass:
        return 1
    if str((row or {}).get("kind") or "") == "conversation":
        klass = normalise_situation_class(klass) or klass
        seed_classes = {normalise_situation_class(item) or item for item in seed_classes}
    return 0 if klass in seed_classes else 2


def _same_thread_seconds() -> int:
    raw = os.environ.get("EPISODA_SAME_THREAD_SECONDS")
    if raw is None or not str(raw).strip():
        return SAME_THREAD_DEFAULT_SECONDS
    try:
        return max(0, int(float(str(raw).strip())))
    except (TypeError, ValueError):
        return SAME_THREAD_DEFAULT_SECONDS


def _meaningful_shared_tag(evidence: Any) -> bool:
    tags = evidence
    if isinstance(evidence, (bytes, bytearray)):
        try:
            tags = json.loads(evidence.decode("utf-8"))
        except (UnicodeDecodeError, TypeError, ValueError):
            return False
    elif isinstance(evidence, str):
        try:
            tags = json.loads(evidence)
        except (TypeError, ValueError):
            return False
    if isinstance(tags, dict):
        tags = tags.get("tags") or tags.get("tag") or ()
    if isinstance(tags, str):
        tags = [tags]
    seen_any = False
    for tag in tags or ():
        text = str(tag or "").strip().lower()
        if not text:
            continue
        seen_any = True
        if text in WEAK_TAGS or DATE_TAG.match(text):
            continue
        return True
    return not seen_any


def expand(
    store: Any,
    episode_ids: Sequence[str],
    *,
    hops: int = 1,
    max_extra: int = 3,
    min_score: float = 0.5,
) -> list[dict]:
    seeds: list[str] = []
    for value in episode_ids or ():
        seed = str(value or "").strip()
        if seed and seed not in seeds:
            seeds.append(seed)
    hops = int(hops)
    max_extra = int(max_extra)
    if not seeds or hops <= 0 or max_extra <= 0:
        return []

    threshold = float(min_score)
    seen: set[str] = set(seeds)
    best: dict[str, dict[str, Any]] = {}
    frontier = list(seeds)
    get_episode = getattr(store, "get_episode", None)
    seed_classes: set[str] = set()
    if callable(get_episode):
        for seed in seeds:
            seed_row = get_episode(seed)
            klass = str((seed_row or {}).get("situation_class") or "").strip()
            if klass:
                seed_classes.add(normalise_situation_class(klass) or klass)
    retracted_of = getattr(store, "retracted_ids", None)
    gone: set[str] = set(retracted_of()) if callable(retracted_of) else set()

    for _ in range(hops):
        candidates: dict[str, dict[str, Any]] = {}
        for source_id in frontier:
            for link in store.links_for_episode(source_id):
                relation = str(link.get("relation") or "")
                try:
                    score = float(link.get("score") or 0.0)
                except (TypeError, ValueError):
                    continue
                if score < threshold:
                    continue
                if relation == "shared_tag":
                    if score < SHARED_TAG_MIN:
                        continue
                    if not _meaningful_shared_tag(link.get("evidence")):
                        continue
                if str(link.get("from_episode_id") or "") == source_id:
                    target = str(link.get("to_episode_id") or "")
                else:
                    target = str(link.get("from_episode_id") or "")
                if not target or target in seen or target in gone:
                    continue
                row = None
                if callable(get_episode):
                    row = get_episode(target)
                    if not row or row.get("forgotten"):
                        continue
                current = candidates.get(target)
                proposal = {
                    "episode_id": target,
                    "via_episode_id": source_id,
                    "relation": relation,
                    "score": _round(score),
                    "_class_rank": _class_rank(seed_classes, row),
                }
                if current is None or (
                    proposal["score"], proposal["relation"], proposal["via_episode_id"]
                ) > (
                    current["score"], current["relation"], current["via_episode_id"]
                ):
                    candidates[target] = proposal

        if not candidates:
            break
        next_frontier: list[str] = []
        for target, proposal in candidates.items():
            best[target] = proposal
            seen.add(target)
            next_frontier.append(target)
        frontier = next_frontier

    ranked = sorted(
        best.values(),
        key=lambda item: (-item["score"], item["_class_rank"], item["episode_id"]),
    )
    return [{k: v for k, v in item.items() if k != "_class_rank"} for item in ranked[:max_extra]]
