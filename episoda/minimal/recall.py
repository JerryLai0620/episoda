"""Pure lexical + RRF recall with bounded read-time exponential decay."""
from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence

from ..episode import parse_anchors
from ..situations import CANONICAL_SITUATIONS, normalise_situation_class
from ..store import episode_readable
from ..synonyms import expand_set
from ..vectors import cosine
from .contracts import Evidence

SITUATIONS = (
    ("對話", ("hi～", "hi!", "hello", "嗨", "你好", "早晨", "在嗎", "在？", "在?", "喺唔喺", "喂", "問你", "搵你", "午安", "晚安")),
    ("收線", ("好咯", "好啦", "得啦", "ok", "okay", "bye", "再見", "收線", "算啦", "冇嘢")),
    ("求救", ("救命", "幫我", "點算", "急", "出事", "唔識", "help")),
    ("抱怨", ("攰", "煩", "嬲", "唔開心", "崩潰", "頂唔順", "灰")),
    ("炫耀", ("成功", "搞掂", "勁", "贏", "出咗", "上市")),
    ("身份", ("邊個", "是誰", "who am i", "身份", "你係邊", "我叫咩", "人格", "價值觀", "價值", "原則", "信念", "道德", "倫理")),
    ("語氣", ("語氣", "點講", "說話方式", "tone", "voice", "溝通", "風格")),
    ("偏好", ("偏好", "鍾意", "喜歡", "prefer", "語言")),
    ("邊界", ("邊界", "私隱", "唔講得", "privacy", "關係", "朋友", "信任", "底線", "反迎合", "討好")),
    ("事實", ("事實", "fact", "確認", "電話", "手機", "號碼")),
    ("工作", ("工作", "返工", "deploy", "project", "上線")),
    ("測試", ("test", "測試", "ping", "hello world")),
    ("提問", ("點解", "如何", "點樣", "咩", "why", "how", "?")),
)

TAG_SITUATIONS = (
    ("對話", ("conversation",)),
    ("身份", ("identity", "persona", "continuity", "values", "ethics", "judgment")),
    ("語氣", ("voice", "taste", "tone")),
    ("偏好", ("preferences", "communication", "work-style")),
    ("邊界", ("boundaries", "privacy", "relationship", "trust")),
    ("事實", ("facts", "confirmed", "uncertainty")),
    ("工作", ("work", "deploy", "tests")),
)

SITUATION_NAMES = frozenset(CANONICAL_SITUATIONS)

_STOP = {"既", "嘅", "係", "同", "我", "你", "佢", "地", "得", "啦", "喇", "咗", "嘢", "一", "個", "就", "都", "唔"}

SEMANTIC_FLOOR = 0.20
FTS_TOP_K = 10
SEMANTIC_TOP_K = 8
LINK_TOP_K = 5
RRF_K = 60
FTS_WEIGHT = 1.15
SEMANTIC_WEIGHT = 1.25
LINK_WEIGHT = 0.6

DECAY_HALF_LIFE_DAYS = 45.0
DECAY_FLOOR = 0.35
PROTECTED_KINDS: frozenset[str] = frozenset({"soul", "decision", "owner_profile", "policy"})


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def situation_of(text: str) -> str:
    low = _normalise(text)
    for name, hints in SITUATIONS:
        if any(h in low for h in hints):
            return name
    return "unknown"


def situation_from_tags(tags: str) -> str:
    low = tags.lower()
    for name, hints in TAG_SITUATIONS:
        if any(h in low for h in hints):
            return name
    return ""


def topics(text: str) -> set[str]:
    low = _normalise(text)
    words = set(re.findall(r"[a-z0-9_]+", low))
    for run in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(run) <= 2:
            words.add(run)
        else:
            words.update(run[i : i + 2] for i in range(len(run) - 1))
    return {w for w in words if w and w not in _STOP}


@lru_cache(maxsize=2048)
def _episode_topics(title: str, body: str, tags: str, anchors: str = "") -> frozenset[str]:
    return frozenset(topics(" ".join((title, body, tags, anchors))))


@lru_cache(maxsize=2048)
def _anchor_topics(anchors: str) -> frozenset[str]:
    if not anchors:
        return frozenset()
    return frozenset(topics(anchors))


def _event_ts(row: Mapping[str, Any]) -> str:
    return str(row.get("ended_at") or row.get("started_at") or row.get("ts") or "").strip()


def _is_protected_row(row: Mapping[str, Any]) -> bool:
    """Return True if an Episode is exempt from read-time decay."""
    if row.get("protected"):
        return True
    if str(row.get("kind") or "").strip().lower() in PROTECTED_KINDS:
        return True
    tags = str(row.get("tags") or "")
    if tags and any(t.strip().lower() == "protected" for t in tags.split(",")):
        return True
    return False


def _parse_ts_seconds(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def read_time_decay(
    row: Mapping[str, Any],
    *,
    now: datetime | float | int | str | None = None,
    half_life_days: float = DECAY_HALF_LIFE_DAYS,
    floor: float = DECAY_FLOOR,
) -> float:
    """Compute bounded exponential read-time decay weight in [floor, 1.0].

    Formula: ``w = floor + (1.0 - floor) * (0.5 ** (age_days / half_life_days))``.
    Exempts ``protected`` rows, disables when ``half_life_days <= 0``, and falls
    back to ``1.0`` on missing or malformed timestamps.
    """
    try:
        hl = float(half_life_days)
    except (TypeError, ValueError):
        return 1.0
    if hl <= 0.0:
        return 1.0
    if _is_protected_row(row):
        return 1.0
    raw_ts = row.get("created_at") or _event_ts(row)
    created_ts = _parse_ts_seconds(raw_ts)
    if created_ts is None:
        return 1.0
    now_ts = _parse_ts_seconds(now) if now is not None else time.time()
    if now_ts is None:
        now_ts = time.time()
    try:
        f = max(0.0, min(1.0, float(floor)))
    except (TypeError, ValueError):
        f = DECAY_FLOOR
    age_days = max(0.0, (now_ts - created_ts) / 86400.0)
    return f + (1.0 - f) * (0.5 ** (age_days / hl))


def _readable(row: dict) -> bool:
    return episode_readable(
        row,
        str(row.get("review_decision") or ""),
        str(row.get("superseded_by") or ""),
    )


def _score_row(
    row: dict,
    want_situation: str,
    want_topics: frozenset[str] | set[str],
    min_score: float,
) -> tuple[Evidence, str, str] | None:
    body = str(row.get("body") or "")
    title = str(row.get("title") or "")
    tags = str(row.get("tags") or "")
    anchors_joined = " ".join(parse_anchors(row.get("anchors")))
    review = str(row.get("review_decision") or "")
    if not episode_readable(row, review, str(row.get("superseded_by") or "")):
        return None
    have_raw = str(row.get("situation_class") or "")
    if have_raw and str(row.get("kind") or "") == "conversation":
        have_raw = normalise_situation_class(have_raw) or have_raw
    have_situation = have_raw or situation_from_tags(tags)
    score = 0.0
    matched: list[str] = []
    situation_hit = False
    if want_situation != "unknown" and have_situation == want_situation:
        score += 0.60
        situation_hit = True
        matched.append(want_situation)
    elif want_situation != "unknown" and have_situation and have_situation not in SITUATION_NAMES:
        score += 0.15
        matched.append(have_situation)
    overlap = want_topics & _episode_topics(title, body, tags, anchors_joined)
    anchor_hit = bool(anchors_joined and (want_topics & _anchor_topics(anchors_joined)))
    distinctive = anchor_hit or any(len(token) >= 3 and token.isascii() for token in overlap)
    if overlap:
        score += min(0.40, 0.10 * len(overlap))
        if distinctive:
            score += 0.10
        matched.extend(sorted(overlap))
    if review == "needs_revision":
        score *= 0.5
    elif review == "provisional":
        score *= 0.85
    strong = situation_hit or distinctive or len(overlap) >= 2
    if score < min_score or not strong:
        return None
    return (
        Evidence(
            episode_id=str(row["id"]),
            title=title,
            narrative=str(row.get("narrative_summary") or body)[:1200],
            situation_class=have_situation,
            tags=tuple(t.strip() for t in tags.split(",") if t.strip()),
            score=round(score, 3),
            matched=tuple(matched),
            kind=str(row.get("kind") or ""),
            unapproved=(review not in ("approved", "provisional")),
            review_status=review or "unreviewed",
            provisional=(review == "provisional"),
            ts=_event_ts(row),
        ),
        str(row.get("kind") or ""),
        tags,
    )


def _rank_key(hit: tuple[Evidence, str, str], want_situation: str) -> tuple:
    ev, kind, tags = hit
    self_rank = 2
    if want_situation == "身份":
        low = tags.lower()
        if kind == "soul" and ("persona" in low or "identity" in low):
            self_rank = 0
        elif kind == "soul":
            self_rank = 1
    return (-ev.score, self_rank, ev.episode_id)


def _fused_key(hit: tuple[Evidence, str, str], want_situation: str) -> tuple:
    ev = hit[0]
    return (-round(ev.fused, 9),) + _rank_key(hit, want_situation)


def lexical_hits(
    candidates: Iterable[dict],
    text: str,
    *,
    min_score: float = 0.20,
) -> list[tuple[Evidence, str, str]]:
    want_situation = situation_of(text)
    want_topics = expand_set(topics(text))
    hits = [
        scored
        for scored in (_score_row(row, want_situation, want_topics, min_score) for row in candidates)
        if scored is not None
    ]
    hits.sort(key=lambda hit: _rank_key(hit, want_situation))
    return hits


def _semantic_hits(
    rows: list[dict],
    vectors: Mapping[str, Any],
    query_vec: Sequence[float],
    *,
    floor: float,
    k: int,
) -> list[tuple[str, float]]:
    if k <= 0 or not vectors or not query_vec:
        return []
    scored: list[tuple[str, float]] = []
    for row in rows:
        episode_id = str(row.get("id") or "")
        vec = vectors.get(episode_id)
        if not vec:
            continue
        try:
            score = cosine(query_vec, vec)
        except ValueError:
            continue
        if score >= floor:
            scored.append((episode_id, score))
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:k]


def _fts_hits(
    rows: list[dict],
    fts_scores: Sequence[tuple[str, float]],
    *,
    k: int,
) -> list[tuple[str, float]]:
    if k <= 0 or not fts_scores:
        return []
    present = {str(row.get("id") or "") for row in rows if _readable(row)}
    out: list[tuple[str, float]] = []
    seen: set[str] = set()
    for episode_id, score in fts_scores:
        eid = str(episode_id or "")
        if not eid or eid in seen or eid not in present:
            continue
        seen.add(eid)
        out.append((eid, float(score)))
        if len(out) >= k:
            break
    return out


def _link_hits(
    rows: list[dict],
    link_scores: Mapping[str, float],
    *,
    k: int,
) -> list[tuple[str, float]]:
    if k <= 0 or not link_scores:
        return []
    present = {str(row.get("id") or "") for row in rows if _readable(row)}
    scored = [
        (str(episode_id), float(score))
        for episode_id, score in link_scores.items()
        if str(episode_id) in present
    ]
    scored.sort(key=lambda pair: (-pair[1], pair[0]))
    return scored[:k]


def _reciprocal_rank_fusion(
    lanes: Iterable[Sequence[str]],
    *,
    k: int,
    weights: Sequence[float] | None = None,
) -> dict[str, float]:
    lanes = list(lanes)
    if weights is None:
        weights = [1.0] * len(lanes)
    fused: dict[str, float] = {}
    for lane, weight in zip(lanes, weights):
        try:
            scale = float(weight)
        except (TypeError, ValueError):
            scale = 1.0
        for rank, episode_id in enumerate(lane, start=1):
            if not episode_id:
                continue
            fused[episode_id] = fused.get(episode_id, 0.0) + scale / (k + rank)
    return fused


def recall(
    candidates: Iterable[dict],
    text: str,
    *,
    limit: int = 5,
    min_score: float = 0.20,
    fts_hits: Sequence[tuple[str, float]] | None = None,
    fts_k: int = FTS_TOP_K,
    vectors: Mapping[str, Any] | None = None,
    query_vec: Sequence[float] | None = None,
    semantic_floor: float = SEMANTIC_FLOOR,
    semantic_k: int = SEMANTIC_TOP_K,
    link_scores: Mapping[str, float] | None = None,
    link_k: int = LINK_TOP_K,
    rrf_k: int = RRF_K,
    now: datetime | float | int | str | None = None,
    decay_half_life_days: float = DECAY_HALF_LIFE_DAYS,
    decay_floor: float = DECAY_FLOOR,
) -> list[Evidence]:
    """Return relevant Episodes ranked by RRF, governance weights, and read-time decay."""
    rows = list(candidates)
    by_id = {str(row.get("id") or ""): row for row in rows}
    want_situation = situation_of(text)
    lexical = lexical_hits(rows, text, min_score=min_score)
    fts = _fts_hits(rows, fts_hits or (), k=fts_k)
    semantic = (
        _semantic_hits(rows, vectors, query_vec, floor=semantic_floor, k=semantic_k)
        if vectors and query_vec
        else []
    )
    links = _link_hits(rows, link_scores or {}, k=link_k)
    if not fts and not semantic and not links:
        ranked_lexical: list[tuple[float, tuple[Evidence, str, str]]] = []
        for hit in lexical:
            ev, _, _ = hit
            row_meta = by_id.get(ev.episode_id) or {}
            w = read_time_decay(
                row_meta,
                now=now,
                half_life_days=decay_half_life_days,
                floor=decay_floor,
            )
            ranked_lexical.append((round(ev.score * w, 6), hit))
        ranked_lexical.sort(
            key=lambda item: (-item[0], _rank_key(item[1], want_situation)[1:])
        )
        return [ev for _, (ev, _, _) in ranked_lexical[:limit]]

    lane_pairs: list[tuple[list[str], float]] = []
    if lexical:
        lane_pairs.append(([ev.episode_id for ev, _, _ in lexical], 1.0))
    if fts:
        lane_pairs.append(([episode_id for episode_id, _ in fts], FTS_WEIGHT))
    if semantic:
        lane_pairs.append(([episode_id for episode_id, _ in semantic], SEMANTIC_WEIGHT))
    if links:
        lane_pairs.append(([episode_id for episode_id, _ in links], LINK_WEIGHT))
    fused = _reciprocal_rank_fusion(
        [ids for ids, _ in lane_pairs],
        k=rrf_k,
        weights=[weight for _, weight in lane_pairs],
    )

    lexicon = {hit[0].episode_id: hit for hit in lexical}
    markers: dict[str, list[str]] = {}
    for episode_id, score in fts:
        markers.setdefault(episode_id, []).append("fts:%.3f" % score)
    for episode_id, score in semantic:
        markers.setdefault(episode_id, []).append("semantic:%.3f" % score)
    for episode_id, score in links:
        markers.setdefault(episode_id, []).append("link:%.3f" % score)

    out: list[tuple[Evidence, str, str]] = []
    for episode_id, score in fused.items():
        row_meta = by_id.get(episode_id) or {}
        row_review = str(row_meta.get("review_decision") or "")
        if row_review == "needs_revision":
            gov_weight = 0.50
        elif row_review == "provisional":
            gov_weight = 0.85
        else:
            gov_weight = 1.0
        decay_weight = read_time_decay(
            row_meta,
            now=now,
            half_life_days=decay_half_life_days,
            floor=decay_floor,
        )
        adj_score = score * gov_weight * decay_weight
        hit = lexicon.get(episode_id)
        if hit is not None:
            evidence, kind, tags = hit
            matched = tuple(evidence.matched) + tuple(
                marker for marker in markers.get(episode_id, ()) if marker not in evidence.matched
            )
            out.append(
                (
                    replace(evidence, matched=matched, fused=round(adj_score, 6)),
                    kind,
                    tags,
                )
            )
            continue
        row = by_id.get(episode_id)
        if row is None or not _readable(row):
            continue
        tags = str(row.get("tags") or "")
        have_situation = str(row.get("situation_class") or "") or situation_from_tags(tags)
        out.append(
            (
                Evidence(
                    episode_id=episode_id,
                    title=str(row.get("title") or ""),
                    narrative=str(row.get("narrative_summary") or row.get("body") or "")[:1200],
                    situation_class=have_situation,
                    tags=tuple(t.strip() for t in tags.split(",") if t.strip()),
                    score=0.0,
                    matched=tuple(markers.get(episode_id, ())),
                    fused=round(adj_score, 6),
                    kind=str(row.get("kind") or ""),
                    unapproved=(row_review not in ("approved", "provisional")),
                    review_status=row_review or "unreviewed",
                    provisional=(row_review == "provisional"),
                    ts=_event_ts(row),
                ),
                str(row.get("kind") or ""),
                tags,
            )
        )
    out.sort(key=lambda hit: _fused_key(hit, want_situation))
    return [ev for ev, _, _ in out[:limit]]


RAW_LABEL = "[未摘要]"
RAW_FALLBACK_LIMIT = 6


def recent_raw_evidence(store, chat: str, *, limit: int = RAW_FALLBACK_LIMIT) -> list[Evidence]:
    if not chat:
        return []
    try:
        if store.chat_has_episodes(chat):
            return []
        rows = store.recent_raw_events(chat, limit=limit)
    except Exception:  # noqa: BLE001
        return []
    out: list[Evidence] = []
    for row in rows:
        body = str(row.get("body") or "").strip()
        if not body:
            continue
        who = str(row.get("sender") or row.get("source") or "").strip()
        out.append(
            Evidence(
                episode_id=f"raw:{row.get('id')}",
                title=f"{RAW_LABEL} {who}".strip(),
                narrative=body[:400],
                situation_class="",
                tags=(RAW_LABEL,),
                score=0.0,
                kind="raw",
                matched=(),
                ts=str(row.get("ts") or "").strip(),
            )
        )
    return out
