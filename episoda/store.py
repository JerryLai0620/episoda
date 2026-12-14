"""Append-only SQLite memory ledger with FTS5 indexing, retraction, and forgetting."""
from __future__ import annotations

import base64
import binascii
import fcntl
import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from .config import ACTOR, DB_PATH
from .episode import Episode, parse_anchors
from .synonyms import contains, expand_set, expand_terms

_WRITE_LOCK_STATE = threading.local()


SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    owner TEXT NOT NULL,
    source TEXT NOT NULL,
    confidence TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_ts ON episodes(ts);
CREATE INDEX IF NOT EXISTS idx_episodes_kind ON episodes(kind);

CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    chat TEXT NOT NULL,
    is_group INTEGER NOT NULL DEFAULT 0,
    addressed INTEGER NOT NULL DEFAULT 0,
    action TEXT NOT NULL,
    tone TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_signals_ts ON signals(ts);

CREATE TABLE IF NOT EXISTS provenance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    chat TEXT NOT NULL,
    source TEXT NOT NULL,
    digest TEXT NOT NULL,
    excerpt TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_provenance_ts ON provenance(ts);

CREATE TABLE IF NOT EXISTS control_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_control_ts ON control_events(ts);

CREATE TABLE IF NOT EXISTS raw_events (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    chat TEXT NOT NULL,
    source TEXT NOT NULL,
    message_id TEXT NOT NULL DEFAULT '',
    sender TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT 'in',
    kind TEXT NOT NULL DEFAULT 'text',
    body TEXT NOT NULL DEFAULT '',
    media TEXT NOT NULL DEFAULT '[]',
    reply_to_message_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_raw_events_ts ON raw_events(ts);
CREATE INDEX IF NOT EXISTS idx_raw_events_chat ON raw_events(chat, ts);
CREATE INDEX IF NOT EXISTS idx_raw_events_message ON raw_events(chat, message_id);

CREATE TABLE IF NOT EXISTS blocks (
    id TEXT PRIMARY KEY,
    chat TEXT NOT NULL,
    started_at TEXT NOT NULL,
    last_at TEXT NOT NULL,
    message_ids TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blocks_chat_status ON blocks(chat, status);
CREATE INDEX IF NOT EXISTS idx_blocks_last_at ON blocks(last_at);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    chat TEXT NOT NULL,
    inbound_id TEXT NOT NULL DEFAULT '',
    route TEXT NOT NULL DEFAULT 'cli',
    status TEXT NOT NULL DEFAULT 'running',
    reply TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    recall_meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_turns_inbound
    ON turns(chat, inbound_id) WHERE inbound_id <> '';
CREATE INDEX IF NOT EXISTS idx_turns_created ON turns(created_at);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    device TEXT NOT NULL DEFAULT '',
    session TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_ts ON chat_messages(ts);

CREATE TRIGGER IF NOT EXISTS episodes_no_update
BEFORE UPDATE ON episodes
BEGIN
    SELECT RAISE(ABORT, 'episodes are append-only');
END;

CREATE TRIGGER IF NOT EXISTS episodes_no_delete
BEFORE DELETE ON episodes
BEGIN
    SELECT RAISE(ABORT, 'episodes are append-only');
END;

CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    situation_class TEXT NOT NULL DEFAULT '',
    confidence TEXT NOT NULL DEFAULT 'observed',
    source_message_id TEXT NOT NULL DEFAULT '',
    supersedes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claims_created ON claims(created_at);

CREATE TABLE IF NOT EXISTS episode_claim_links (
    episode_id TEXT NOT NULL,
    claim_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (episode_id, claim_id)
);

CREATE TABLE IF NOT EXISTS meters (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    closeness REAL NOT NULL,
    safety REAL NOT NULL,
    confusion REAL NOT NULL,
    energy REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'unobserved',
    updated_at TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS claims_no_update
BEFORE UPDATE ON claims
BEGIN
    SELECT RAISE(ABORT, 'claims are append-only');
END;

CREATE TRIGGER IF NOT EXISTS claims_no_delete
BEFORE DELETE ON claims
BEGIN
    SELECT RAISE(ABORT, 'claims are append-only');
END;

CREATE TABLE IF NOT EXISTS episode_reviews (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL DEFAULT 'owner',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episode_reviews_episode
    ON episode_reviews(episode_id, created_at);

CREATE TRIGGER IF NOT EXISTS episode_reviews_no_update
BEFORE UPDATE ON episode_reviews
BEGIN
    SELECT RAISE(ABORT, 'episode reviews are append-only');
END;

CREATE TRIGGER IF NOT EXISTS episode_reviews_no_delete
BEFORE DELETE ON episode_reviews
BEGIN
    SELECT RAISE(ABORT, 'episode reviews are append-only');
END;

CREATE TABLE IF NOT EXISTS episode_links (
    id TEXT PRIMARY KEY,
    from_episode_id TEXT NOT NULL,
    to_episode_id TEXT NOT NULL,
    relation TEXT NOT NULL DEFAULT 'related',
    score REAL NOT NULL DEFAULT 0.0,
    evidence TEXT NOT NULL DEFAULT '{}',
    created_by TEXT NOT NULL DEFAULT 'stance',
    created_at TEXT NOT NULL,
    UNIQUE(from_episode_id, to_episode_id, relation),
    CHECK(from_episode_id <> to_episode_id)
);
CREATE INDEX IF NOT EXISTS idx_episode_links_from
    ON episode_links(from_episode_id, created_at);
CREATE INDEX IF NOT EXISTS idx_episode_links_to
    ON episode_links(to_episode_id, created_at);

CREATE TRIGGER IF NOT EXISTS episode_links_no_update
BEFORE UPDATE ON episode_links
BEGIN
    SELECT RAISE(ABORT, 'episode links are append-only');
END;

CREATE TRIGGER IF NOT EXISTS episode_links_no_delete
BEFORE DELETE ON episode_links
BEGIN
    SELECT RAISE(ABORT, 'episode links are append-only');
END;

CREATE TABLE IF NOT EXISTS episode_drafts (
    id TEXT PRIMARY KEY,
    chat TEXT NOT NULL,
    window_start TEXT NOT NULL DEFAULT '',
    window_end TEXT NOT NULL DEFAULT '',
    message_ids TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    model TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 1,
    payload TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episode_drafts_chat
    ON episode_drafts(chat, status, updated_at);

CREATE TABLE IF NOT EXISTS episode_embeddings (
    episode_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    text_hash TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episode_forget_events (
    id TEXT PRIMARY KEY,
    episode_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    due_at TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    review_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episode_forget_events_ep
    ON episode_forget_events(episode_id, created_at);

CREATE TABLE IF NOT EXISTS episode_tombstones (
    episode_id TEXT PRIMARY KEY,
    forgotten_at TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    body_sha256 TEXT NOT NULL,
    title_sha256 TEXT NOT NULL,
    review_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS episode_retractions (
    episode_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'stance',
    created_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS episode_retractions_no_update
BEFORE UPDATE ON episode_retractions
BEGIN
    SELECT RAISE(ABORT, 'retractions are append-only');
END;
CREATE TRIGGER IF NOT EXISTS episode_retractions_no_delete
BEFORE DELETE ON episode_retractions
BEGIN
    SELECT RAISE(ABORT, 'retractions are append-only');
END;

CREATE TABLE IF NOT EXISTS rolling_memories (
    session TEXT PRIMARY KEY,
    chat TEXT NOT NULL DEFAULT '',
    is_group INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    covered_until_ts TEXT NOT NULL DEFAULT '',
    covered_until_msg_id TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    summary_md TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rolling_memories_chat ON rolling_memories(chat, updated_at);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session_ts ON chat_messages(session, ts);
"""

NOT_RETRACTED = "id NOT IN (SELECT episode_id FROM episode_retractions)"

NOT_FORGOTTEN = (
    "id NOT IN (SELECT latest.episode_id FROM episode_forget_events latest"
    " WHERE latest.kind IN ('quarantined', 'applied')"
    " AND NOT EXISTS (SELECT 1 FROM episode_forget_events newer"
    "  WHERE newer.episode_id = latest.episode_id"
    "  AND (newer.created_at > latest.created_at"
    "   OR (newer.created_at = latest.created_at AND newer.rowid > latest.rowid))))"
)

PINNED_KINDS = ("soul", "owner_profile")

_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
_ASCII_WORD_RE = re.compile(r"[a-z0-9]+")

_FTS_STOP: frozenset[str] = frozenset({
    "the", "is", "are", "was", "were", "to", "of", "in", "on", "at", "for",
    "and", "or", "it", "be", "by", "as", "an",
    "既", "嘅", "係", "同", "我", "你", "佢", "地", "得", "啦", "喇", "咗",
    "嘢", "一", "個", "就", "都", "唔", "嗎", "呢", "囉", "喎", "呀", "啊",
    "吧", "點解", "點樣", "什麼", "之後", "一個", "可以", "唔係", "係咪",
    "有冇", "冇嘢",
})


def _fts_tokens(text: str) -> list[str]:
    """Tokenise mixed CJK and Latin/numeric text for SQLite FTS5 unicode61."""
    low = str(text or "").lower()
    if not low.strip():
        return []
    tokens: list[str] = []
    for word in _ASCII_WORD_RE.findall(low):
        if word in _FTS_STOP:
            continue
        if len(word) >= 2 or word.isdigit():
            tokens.append(word)
    for run in _CJK_RUN_RE.findall(low):
        if len(run) == 1:
            if run not in _FTS_STOP:
                tokens.append(run)
        else:
            for idx in range(len(run) - 1):
                gram = run[idx:idx + 2]
                if gram not in _FTS_STOP:
                    tokens.append(gram)
    return tokens


def _fts_segment(text: str) -> str:
    return " ".join(_fts_tokens(text))


def _fts_query_expr(query: str) -> tuple[str, set[str]]:
    base = set(_fts_tokens(query))
    if not base:
        return "", set()
    expanded_raw = expand_set(base)
    expanded: set[str] = set()
    for term in expanded_raw:
        clean = term.strip().lower()
        if not clean:
            continue
        sub = _fts_tokens(clean)
        if sub:
            expanded.update(sub)
        elif clean not in _FTS_STOP:
            expanded.add(clean)
    safe_terms = sorted(
        tok.replace('"', "") for tok in expanded if tok and tok.replace('"', "")
    )
    if not safe_terms:
        return "", set()
    expr = " OR ".join(f'"{tok}"' for tok in safe_terms)
    return expr, set(safe_terms)


def episode_readable(row: dict, review: str = "", superseded_by: str = "") -> bool:
    """Single read gate enforced across recall, FTS, search, and briefs."""
    if review == "rejected" or superseded_by:
        return False
    if str(row.get("id") or "").startswith("ep_block_bl_") and review != "approved":
        return False
    return True


class Store:
    def __init__(self, path: Path | str = DB_PATH):
        raw_path = str(path)
        self._is_memory = raw_path == ":memory:" or raw_path.startswith("file::memory:")
        self._mem_lock = threading.RLock()
        self.path = Path(raw_path)
        if not self._is_memory:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(raw_path, timeout=15, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        with self.write_lock():
            self.conn.execute("PRAGMA busy_timeout=15000")
            if not self._is_memory:
                self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self._ensure_schema()

    def _ensure_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self._migrate_columns("episodes", {
            "block_id": "TEXT NOT NULL DEFAULT ''",
            "chat": "TEXT NOT NULL DEFAULT ''",
            "started_at": "TEXT NOT NULL DEFAULT ''",
            "ended_at": "TEXT NOT NULL DEFAULT ''",
            "message_ids": "TEXT NOT NULL DEFAULT ''",
            "media_refs": "TEXT NOT NULL DEFAULT '[]'",
            "subjective_thought": "TEXT NOT NULL DEFAULT ''",
            "meters_snapshot": "TEXT NOT NULL DEFAULT '{}'",
            "reconciliation_log": "TEXT NOT NULL DEFAULT '{}'",
            "narrative_summary": "TEXT NOT NULL DEFAULT ''",
            "situation_class": "TEXT NOT NULL DEFAULT ''",
            "start_msg_id": "TEXT NOT NULL DEFAULT ''",
            "end_msg_id": "TEXT NOT NULL DEFAULT ''",
            "anchors": "TEXT NOT NULL DEFAULT '[]'",
        })
        self._migrate_columns("raw_events", {
            "reply_to_message_id": "TEXT NOT NULL DEFAULT ''",
            "reply_to_meta": "TEXT NOT NULL DEFAULT '{}'",
            "sender_name": "TEXT NOT NULL DEFAULT ''",
            "chat_name": "TEXT NOT NULL DEFAULT ''",
        })
        self._migrate_columns("turns", {
            "batch_ids": "TEXT NOT NULL DEFAULT ''",
            "recall_meta": "TEXT NOT NULL DEFAULT '{}'",
        })
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_episodes_chat_ts ON episodes(chat, ts)"
        )
        self._fts_enabled = False
        self._ensure_fts()
        self.conn.commit()

    def _ensure_fts(self) -> None:
        try:
            self.conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5("
                " episode_id UNINDEXED, title, summary, body, tags, anchors,"
                " tokenize='unicode61'"
                ")"
            )
            self._fts_enabled = True
        except sqlite3.OperationalError:
            self._fts_enabled = False
            return
        self.sync_episodes_fts()

    def _index_episode_fts(self, row: dict[str, Any]) -> None:
        if not getattr(self, "_fts_enabled", False):
            return
        episode_id = str(row.get("id") or "").strip()
        if not episode_id:
            return
        anchors_joined = " ".join(parse_anchors(row.get("anchors")))
        self.conn.execute(
            "DELETE FROM episodes_fts WHERE episode_id = ?", (episode_id,)
        )
        self.conn.execute(
            "INSERT INTO episodes_fts (episode_id, title, summary, body, tags, anchors)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                episode_id,
                _fts_segment(str(row.get("title") or "")),
                _fts_segment(str(row.get("narrative_summary") or "")),
                _fts_segment(str(row.get("body") or "")),
                _fts_segment(str(row.get("tags") or "")),
                _fts_segment(anchors_joined),
            ),
        )

    def _remove_episode_fts(self, episode_id: str) -> None:
        if not getattr(self, "_fts_enabled", False) or not episode_id:
            return
        self.conn.execute(
            "DELETE FROM episodes_fts WHERE episode_id = ?", (str(episode_id),)
        )

    def sync_episodes_fts(self, *, rebuild: bool = False) -> int:
        if not getattr(self, "_fts_enabled", False):
            return 0
        if rebuild:
            self.conn.execute("DELETE FROM episodes_fts")
        else:
            self.conn.execute(
                f"DELETE FROM episodes_fts WHERE episode_id NOT IN ("
                f" SELECT id FROM episodes WHERE {NOT_RETRACTED} AND {NOT_FORGOTTEN}"
                f")"
            )
        missing = self.conn.execute(
            "SELECT id, title, narrative_summary, body, tags, anchors FROM episodes"
            f" WHERE {NOT_RETRACTED} AND {NOT_FORGOTTEN}"
            " AND id NOT IN (SELECT episode_id FROM episodes_fts)"
        ).fetchall()
        for row in missing:
            self._index_episode_fts(dict(row))
        return len(missing)

    def _migrate_columns(self, table: str, wanted: dict[str, str]) -> None:
        have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for column, decl in wanted.items():
            if column not in have:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    @contextmanager
    def write_lock(self):
        if self._is_memory:
            with self._mem_lock:
                yield
            return
        resolved = self.path.resolve()
        key = str(resolved)
        held = getattr(_WRITE_LOCK_STATE, "held", None)
        if held is None:
            held = {}
            _WRITE_LOCK_STATE.held = held
        current = held.get(key)
        if current is not None:
            current[1] += 1
            try:
                yield
            finally:
                current[1] -= 1
            return
        lock_path = resolved.with_name(resolved.name + ".write.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        held[key] = [handle, 1]
        try:
            yield
        finally:
            entry = held.get(key)
            if entry is not None:
                entry[1] -= 1
                if entry[1] <= 0:
                    held.pop(key, None)
                    try:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                    finally:
                        handle.close()

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self):
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except Exception:
            if self.conn.in_transaction:
                self.conn.rollback()
            raise
        else:
            if self.conn.in_transaction:
                self.conn.commit()

    def episode_exists(self, episode_id: str) -> bool:
        return (
            self.conn.execute("SELECT 1 FROM episodes WHERE id=?", (episode_id,)).fetchone()
            is not None
        )

    # --- forgetting & retraction -------------------------------------
    def latest_forget_events(self, episode_ids: Iterable[str] | None = None) -> dict[str, dict]:
        ids = [str(i) for i in episode_ids if i] if episode_ids is not None else None
        if ids is not None and not ids:
            return {}
        params: tuple[Any, ...] = ()
        where = ""
        if ids is not None:
            marks = ",".join("?" for _ in ids)
            where = f" WHERE episode_id IN ({marks})"
            params = tuple(ids)
        rows = self.conn.execute(
            "SELECT * FROM episode_forget_events" + where + " ORDER BY created_at ASC, rowid ASC",
            params,
        ).fetchall()
        latest: dict[str, dict] = {}
        for row in rows:
            item = dict(row)
            latest[str(item["episode_id"])] = item
        return latest

    def forgotten_map(self, episode_ids: Iterable[str]) -> dict[str, dict]:
        latest = self.latest_forget_events(episode_ids)
        out: dict[str, dict] = {}
        for episode_id, event in latest.items():
            kind = str(event.get("kind") or "")
            if kind not in {"quarantined", "applied"}:
                continue
            out[episode_id] = {
                "state": "applied" if kind == "applied" else "quarantined",
                "since": event.get("created_at", ""),
                "due_at": event.get("due_at", ""),
                "reason": event.get("reason", ""),
                "review_id": event.get("review_id", ""),
            }
        return out

    def retract_episode(self, episode_id: str, reason: str, *, created_by: str = "stance") -> bool:
        """Exclude an Episode from recall while preserving its ledger row for audit."""
        if not episode_id or not self.episode_exists(episode_id):
            return False
        try:
            self.conn.execute(
                "INSERT INTO episode_retractions"
                " (episode_id, reason, created_by, created_at) VALUES (?, ?, ?, ?)",
                (episode_id, str(reason or ""), created_by, self.now_iso()),
            )
            self._remove_episode_fts(episode_id)
            return True
        except sqlite3.IntegrityError:
            return False

    def retracted_map(self, episode_ids: Iterable[str] | None = None) -> dict[str, dict]:
        if episode_ids is None:
            rows = self.conn.execute(
                "SELECT episode_id, reason, created_by, created_at FROM episode_retractions"
            ).fetchall()
        else:
            ids = [str(item) for item in episode_ids if str(item)]
            if not ids:
                return {}
            placeholders = ",".join("?" for _ in ids)
            rows = self.conn.execute(
                "SELECT episode_id, reason, created_by, created_at FROM episode_retractions"
                f" WHERE episode_id IN ({placeholders})",
                ids,
            ).fetchall()
        return {str(row["episode_id"]): dict(row) for row in rows}

    def retracted_ids(self, episode_ids: Iterable[str] | None = None) -> set[str]:
        return set(self.retracted_map(episode_ids))

    def redact_episode(self, row: dict, forgotten: dict | None = None) -> dict:
        if not forgotten:
            return row
        out = dict(row)
        for field in (
            "tags", "block_id", "chat", "started_at", "ended_at", "message_ids",
            "subjective_thought", "narrative_summary", "situation_class",
            "start_msg_id", "end_msg_id",
        ):
            if field in out:
                out[field] = ""
        out["title"] = "[已遺忘]"
        out["body"] = "[已遺忘]"
        out["media_refs"] = "[]"
        out["anchors"] = "[]"
        out["meters_snapshot"] = "{}"
        out["reconciliation_log"] = "{}"
        out["forgotten"] = dict(forgotten)
        return out

    def schedule_forget(
        self, episode_id: str, due_at: str, *, reason: str = "", review_id: str = ""
    ) -> dict | None:
        latest = self.latest_forget_events([episode_id]).get(episode_id)
        if latest and latest.get("kind") in {"quarantined", "applied"}:
            return latest
        created = self.now_iso()
        event_id = "fgt_" + hashlib.sha256(
            f"{episode_id}:{created}:{uuid.uuid4().hex}".encode("utf-8")
        ).hexdigest()[:16]
        self.conn.execute(
            "INSERT INTO episode_forget_events"
            " (id, episode_id, kind, due_at, reason, review_id, created_at)"
            " VALUES (?, ?, 'quarantined', ?, ?, ?, ?)",
            (event_id, episode_id, due_at, reason, review_id, created),
        )
        self._remove_episode_fts(episode_id)
        return self.latest_forget_events([episode_id])[episode_id]

    def cancel_forget(self, episode_id: str, *, reason: str = "", review_id: str = "") -> bool:
        latest = self.latest_forget_events([episode_id]).get(episode_id)
        if not latest or latest.get("kind") != "quarantined":
            return False
        created = self.now_iso()
        event_id = "fgt_" + hashlib.sha256(
            f"{episode_id}:cancel:{created}:{uuid.uuid4().hex}".encode("utf-8")
        ).hexdigest()[:16]
        self.conn.execute(
            "INSERT INTO episode_forget_events"
            " (id, episode_id, kind, due_at, reason, review_id, created_at)"
            " VALUES (?, ?, 'cancelled', '', ?, ?, ?)",
            (event_id, episode_id, reason, review_id, created),
        )
        if episode_id not in self.retracted_ids([episode_id]):
            ep = self.get_episode(episode_id, include_forgotten=True)
            if ep:
                self._index_episode_fts(ep)
        return True

    def apply_due_forgets(self, now_iso: str | None = None) -> int:
        current = now_iso or self.now_iso()
        latest = self.latest_forget_events()
        applied = 0
        for episode_id, event in latest.items():
            if event.get("kind") != "quarantined":
                continue
            due_at = str(event.get("due_at") or "")
            if not due_at or due_at > current:
                continue
            if self._apply_tombstone(
                episode_id,
                reason=str(event.get("reason") or ""),
                review_id=str(event.get("review_id") or ""),
                forgotten_at=current,
            ):
                applied += 1
        return applied

    def _apply_tombstone(
        self, episode_id: str, *, reason: str, review_id: str, forgotten_at: str
    ) -> bool:
        if self.conn.execute(
            "SELECT 1 FROM episode_tombstones WHERE episode_id=?", (episode_id,)
        ).fetchone():
            return False
        ep = self.get_episode(episode_id, include_forgotten=True)
        if not ep:
            return False
        body_hash = hashlib.sha256(str(ep.get("body") or "").encode("utf-8")).hexdigest()
        title_hash = hashlib.sha256(str(ep.get("title") or "").encode("utf-8")).hexdigest()
        try:
            self.conn.execute(
                "INSERT INTO episode_tombstones"
                " (episode_id, forgotten_at, reason, body_sha256, title_sha256,"
                "  review_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (episode_id, forgotten_at, reason, body_hash, title_hash, review_id, self.now_iso()),
            )
        except sqlite3.IntegrityError:
            return False
        created = self.now_iso()
        event_id = "fgt_" + hashlib.sha256(
            f"{episode_id}:applied:{created}:{uuid.uuid4().hex}".encode("utf-8")
        ).hexdigest()[:16]
        self.conn.execute(
            "INSERT INTO episode_forget_events"
            " (id, episode_id, kind, due_at, reason, review_id, created_at)"
            " VALUES (?, ?, 'applied', '', ?, ?, ?)",
            (event_id, episode_id, reason, review_id, created),
        )
        self._remove_episode_fts(episode_id)
        self.append_control(
            "system",
            "forget_episode",
            episode_id,
            {
                "review_id": review_id,
                "reason": reason,
                "forgotten_at": forgotten_at,
                "body_sha256": body_hash,
            },
        )
        return True

    def rejected_reviews(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM episode_reviews ORDER BY created_at ASC, rowid ASC"
        ).fetchall()
        latest: dict[str, dict] = {}
        for row in rows:
            item = dict(row)
            latest[str(item["episode_id"])] = item
        return [r for r in latest.values() if r.get("decision") == "rejected"]

    def get_episode(self, episode_id: str, *, include_forgotten: bool = False) -> dict | None:
        row = self.conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        if include_forgotten:
            return item
        return self.redact_episode(item, self.forgotten_map([episode_id]).get(episode_id))

    def episode_owners_by_message_id(self) -> dict[str, list[str]]:
        owners: dict[str, list[str]] = {}
        for row in self.conn.execute("SELECT id, message_ids FROM episodes"):
            for message_id in str(row["message_ids"] or "").split(","):
                if message_id:
                    owners.setdefault(message_id, []).append(str(row["id"]))
        return owners

    def insert_episode(self, ep: Episode) -> bool:
        row = ep.as_row()
        try:
            columns = (
                "id", "ts", "kind", "owner", "source", "confidence", "title", "body", "tags",
                "block_id", "chat", "started_at", "ended_at", "message_ids", "media_refs",
                "subjective_thought", "meters_snapshot", "reconciliation_log", "narrative_summary",
                "situation_class", "start_msg_id", "end_msg_id", "anchors",
            )
            self.conn.execute(
                f"INSERT INTO episodes ({', '.join(columns)}, created_at)"
                f" VALUES ({', '.join('?' for _ in columns)}, ?)",
                tuple(row[c] for c in columns) + (self.now_iso(),),
            )
            self._index_episode_fts(row)
            return True
        except sqlite3.IntegrityError:
            return False

    # --- episode drafts & reviews ------------------------------------
    def get_episode_draft(self, draft_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM episode_drafts WHERE id=?", (draft_id,)).fetchone()
        return dict(row) if row else None

    def write_episode_draft(
        self,
        *,
        draft_id: str,
        chat: str,
        window_start: str,
        window_end: str,
        message_ids: Iterable[str],
        status: str,
        model: str = "",
        payload: dict | str | None = None,
        error: str = "",
    ) -> bool:
        mids = ",".join(str(item) for item in message_ids if str(item))
        payload_text = payload if isinstance(payload, str) else json.dumps(payload or {}, ensure_ascii=False)
        existing = self.get_episode_draft(draft_id)
        if existing is None:
            self.conn.execute(
                "INSERT INTO episode_drafts"
                " (id, chat, window_start, window_end, message_ids, status, model,"
                "  revision, payload, error, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (
                    draft_id, chat, window_start, window_end, mids, status, model,
                    payload_text, error, self.now_iso(), self.now_iso(),
                ),
            )
        else:
            self.conn.execute(
                "UPDATE episode_drafts SET chat=?, window_start=?, window_end=?,"
                " message_ids=?, status=?, model=?, revision=revision+1,"
                " payload=?, error=?, updated_at=? WHERE id=?",
                (
                    chat, window_start, window_end, mids, status, model,
                    payload_text, error, self.now_iso(), draft_id,
                ),
            )
        return True

    def insert_episode_review(
        self,
        review_id: str,
        episode_id: str,
        decision: str,
        *,
        note: str = "",
        reviewer: str | None = None,
        created_at: str | None = None,
    ) -> bool:
        if not self.episode_exists(episode_id):
            raise KeyError(f"unknown episode: {episode_id}")
        reviewer = reviewer or ACTOR
        try:
            self.conn.execute(
                "INSERT INTO episode_reviews"
                " (id, episode_id, decision, note, reviewer, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (review_id, episode_id, decision, note, reviewer, created_at or self.now_iso()),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def reviews_for_episode(self, episode_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM episode_reviews WHERE episode_id=? ORDER BY created_at, rowid",
            (episode_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def latest_reviews(self, episode_ids: Iterable[str]) -> dict[str, dict]:
        ids = [str(i) for i in episode_ids if i]
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM episode_reviews WHERE episode_id IN ({marks}) ORDER BY created_at, rowid",
            tuple(ids),
        ).fetchall()
        latest: dict[str, dict] = {}
        for row in rows:
            d = dict(row)
            latest[d["episode_id"]] = d
        return latest

    def read_gate(self, rows: Iterable[dict]) -> list[dict]:
        items = [dict(r) for r in rows]
        ids = [str(r.get("id")) for r in items if r.get("id")]
        reviews = self.latest_reviews(ids)
        superseded = self.superseded_map(ids)
        out: list[dict] = []
        for row in items:
            episode_id = str(row.get("id") or "")
            decision = str((reviews.get(episode_id) or {}).get("decision") or "")
            if episode_readable(row, decision, superseded.get(episode_id, "")):
                out.append(row)
        return out

    # --- raw events / blocks -----------------------------------------
    def insert_raw_event(self, ev) -> bool:
        row = ev.as_row()
        try:
            self.conn.execute(
                "INSERT INTO raw_events (id, ts, chat, source, message_id, sender, direction,"
                " kind, body, media, reply_to_message_id, reply_to_meta, sender_name, chat_name, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], row["ts"], row["chat"], row["source"], row["message_id"],
                    row["sender"], row["direction"], row["kind"], row["body"], row["media"],
                    row.get("reply_to_message_id", ""), row.get("reply_to_meta", "{}"),
                    row.get("sender_name", ""), row.get("chat_name", ""), self.now_iso(),
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def raw_event_exists(self, event_id: str) -> bool:
        return (
            self.conn.execute("SELECT 1 FROM raw_events WHERE id=?", (event_id,)).fetchone()
            is not None
        )

    def list_raw_events(self, chat: str, limit: int = 500) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, ts, chat, source, message_id, sender, direction, kind, body, media,"
            " reply_to_message_id, reply_to_meta, sender_name, chat_name FROM raw_events WHERE chat=?"
            " ORDER BY ts ASC LIMIT ?",
            (chat, max(1, min(int(limit), 2000))),
        ).fetchall()
        return [dict(r) for r in rows]

    def chat_has_episodes(self, chat: str) -> bool:
        if not chat:
            return False
        return (
            self.conn.execute(
                f"SELECT 1 FROM episodes WHERE chat=? AND {NOT_RETRACTED} AND {NOT_FORGOTTEN} LIMIT 1",
                (chat,),
            ).fetchone()
            is not None
        )

    def recent_raw_events(self, chat: str, limit: int = 6) -> list[dict]:
        if not chat:
            return []
        rows = self.conn.execute(
            "SELECT id, ts, chat, source, message_id, sender, direction, kind, body, media,"
            " reply_to_message_id, reply_to_meta, sender_name, chat_name FROM raw_events WHERE chat=?"
            " ORDER BY ts DESC, rowid DESC LIMIT ?",
            (chat, max(1, min(int(limit), 20))),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def raw_events(self, chat: str = "", query: str = "", limit: int = 40) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        rows = self.conn.execute(
            "SELECT ts, chat, sender, direction, kind, body, media FROM raw_events"
            " WHERE (? = '' OR chat LIKE '%' || ? || '%')"
            " AND (? = '' OR body LIKE '%' || ? || '%')"
            " ORDER BY ts DESC LIMIT ?",
            (chat, chat, query, query, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def raw_event_by_message_id(self, chat: str, message_id: str) -> dict | None:
        if not message_id:
            return None
        row = self.conn.execute(
            "SELECT * FROM raw_events WHERE chat=? AND message_id=? ORDER BY ts DESC, rowid DESC LIMIT 1",
            (chat, message_id),
        ).fetchone()
        if row is not None:
            return dict(row)
        if message_id.startswith("b1:"):
            return None
        rows = self.conn.execute(
            "SELECT * FROM raw_events WHERE chat=? AND message_id LIKE 'b1:%' ORDER BY ts DESC, rowid DESC LIMIT 5000",
            (chat,),
        ).fetchall()
        for candidate in rows:
            if self._stanza_id(candidate["message_id"]) == message_id:
                return dict(candidate)
        return None

    @staticmethod
    def _stanza_id(opaque_id: str) -> str:
        if not opaque_id.startswith("b1:"):
            return opaque_id
        try:
            raw = opaque_id[3:]
            raw += "=" * (-len(raw) % 4)
            payload = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")))
            return str(payload.get("id") or "")
        except (ValueError, binascii.Error, json.JSONDecodeError, UnicodeDecodeError):
            return ""

    def block_for_event(self, event_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM blocks WHERE (',' || message_ids || ',') LIKE ? ORDER BY last_at DESC, rowid DESC LIMIT 1",
            (f"%,{event_id},%",),
        ).fetchone()
        return dict(row) if row else None

    def episode_for_event(self, event_id: str) -> dict | None:
        if not event_id:
            return None
        row = self.conn.execute(
            "SELECT * FROM episodes WHERE (',' || message_ids || ',') LIKE ? ORDER BY ts DESC, rowid DESC LIMIT 1",
            (f"%,{event_id},%",),
        ).fetchone()
        return dict(row) if row else None

    def insert_episode_link(
        self,
        *,
        from_episode_id: str = "",
        to_episode_id: str = "",
        from_id: str = "",
        to_id: str = "",
        relation: str,
        score: float,
        evidence: dict | None = None,
        created_by: str = "stance",
    ) -> bool:
        from_episode_id = str(from_episode_id or from_id or "").strip()
        to_episode_id = str(to_episode_id or to_id or "").strip()
        if not from_episode_id or not to_episode_id or from_episode_id == to_episode_id:
            return False
        link_id = "lnk_" + hashlib.sha1(
            f"{from_episode_id}|{to_episode_id}|{relation}".encode("utf-8")
        ).hexdigest()[:20]
        try:
            self.conn.execute(
                "INSERT INTO episode_links"
                " (id, from_episode_id, to_episode_id, relation, score, evidence,"
                "  created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    link_id,
                    from_episode_id,
                    to_episode_id,
                    relation,
                    max(0.0, min(float(score), 1.0)),
                    json.dumps(evidence or {}, ensure_ascii=False),
                    created_by,
                    self.now_iso(),
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def links_for_episode(self, episode_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM episode_links WHERE from_episode_id=? OR to_episode_id=? ORDER BY created_at, rowid",
            (episode_id, episode_id),
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            try:
                d["evidence"] = json.loads(d.get("evidence") or "{}")
            except json.JSONDecodeError:
                d["evidence"] = {}
            out.append(d)
        return out

    def context_for_episode(self, episode_id: str, *, before: int = 10, after: int = 10) -> list[dict]:
        if self.forgotten_map([episode_id]).get(episode_id):
            return []
        ep = self.get_episode(episode_id, include_forgotten=True)
        if not ep:
            return []
        ids = [i for i in str(ep.get("message_ids") or "").split(",") if i]
        start_id = str(ep.get("start_msg_id") or "") or (ids[0] if ids else "")
        end_id = str(ep.get("end_msg_id") or "") or (ids[-1] if ids else "")
        chat = str(ep.get("chat") or "")
        before = max(0, min(int(before), 50))
        after = max(0, min(int(after), 50))

        selected: dict[str, dict] = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            for row in self.conn.execute(
                f"SELECT * FROM raw_events WHERE id IN ({marks})", tuple(ids)
            ).fetchall():
                selected[row["id"]] = dict(row)

        def boundary(event_id: str) -> dict | None:
            if not event_id:
                return None
            row = self.conn.execute("SELECT * FROM raw_events WHERE id=?", (event_id,)).fetchone()
            return dict(row) if row else None

        start = boundary(start_id)
        end = boundary(end_id)
        if start:
            for row in self.conn.execute(
                "SELECT * FROM raw_events WHERE chat=? AND ts < ? ORDER BY ts DESC, rowid DESC LIMIT ?",
                (chat, start["ts"], before),
            ).fetchall():
                selected[row["id"]] = dict(row)
        if end:
            for row in self.conn.execute(
                "SELECT * FROM raw_events WHERE chat=? AND ts > ? ORDER BY ts ASC, rowid ASC LIMIT ?",
                (chat, end["ts"], after),
            ).fetchall():
                selected[row["id"]] = dict(row)
        return sorted(selected.values(), key=lambda r: (r.get("ts", ""), r.get("id", "")))

    def open_block(self, chat: str, *, max_gap_seconds: int = 1200):
        row = self.conn.execute(
            "SELECT * FROM blocks WHERE chat=? AND status='open' ORDER BY last_at DESC LIMIT 1",
            (chat,),
        ).fetchone()
        if row is None:
            return None
        from datetime import datetime
        from .config import now

        try:
            last = datetime.fromisoformat(row["last_at"])
            if (now() - last).total_seconds() > max_gap_seconds:
                return None
        except ValueError:
            return None
        return dict(row)

    def recent_block_messages(self, block_id: str, *, limit: int = 12) -> list[dict]:
        row = self.conn.execute("SELECT message_ids FROM blocks WHERE id=?", (block_id,)).fetchone()
        if row is None:
            return []
        ids = [x for x in (row["message_ids"] or "").split(",") if x]
        if not ids:
            return []
        ids = ids[-max(1, min(int(limit), 50)) :]
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM raw_events WHERE id IN ({marks}) ORDER BY ts ASC", ids
        ).fetchall()
        return [dict(r) for r in rows]

    # --- Turn ledger ---------------------------------------------------
    def begin_turn(
        self,
        chat: str,
        inbound_id: str = "",
        *,
        route: str = "cli",
        turn_id: str = "",
        batch_ids: Iterable[str] = (),
    ) -> dict:
        chat = str(chat or "").strip() or "cli"
        inbound_id = str(inbound_id or "").strip()
        if inbound_id:
            existing = self.conn.execute(
                "SELECT * FROM turns WHERE chat=? AND inbound_id=?",
                (chat, inbound_id),
            ).fetchone()
            if existing is not None:
                return dict(existing)
        clean_batch = ",".join(
            dict.fromkeys(str(mid).strip() for mid in (batch_ids or ()) if str(mid).strip())
        )
        turn_id = turn_id or ("turn_" + uuid.uuid4().hex[:16])
        stamp = self.now_iso()
        try:
            self.conn.execute(
                "INSERT INTO turns (id, chat, inbound_id, route, status, reply, error,"
                " batch_ids, created_at, updated_at) VALUES (?, ?, ?, ?, 'running', '', '', ?, ?, ?)",
                (turn_id, chat, inbound_id, str(route or "cli"), clean_batch, stamp, stamp),
            )
        except sqlite3.IntegrityError:
            row = self.conn.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
            if row is not None:
                return dict(row)
            raise
        row = self.conn.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
        return dict(row)

    def find_answered_turn_for_any(self, chat: str, message_ids: Iterable[str]) -> dict | None:
        clean_chat = str(chat or "").strip() or "cli"
        wanted = {str(mid).strip() for mid in (message_ids or ()) if str(mid).strip()}
        if not wanted:
            return None
        rows = self.conn.execute(
            "SELECT * FROM turns WHERE chat=? AND status='answered' AND reply<>'' ORDER BY created_at DESC LIMIT 30",
            (clean_chat,),
        ).fetchall()
        for row in rows:
            if str(row["inbound_id"] or "").strip() in wanted:
                return dict(row)
            batch_raw = str(row["batch_ids"] or "")
            if batch_raw:
                covered = {item.strip() for item in batch_raw.split(",") if item.strip()}
                if covered & wanted:
                    return dict(row)
        return None

    def finish_turn(self, turn_id: str, reply: str) -> dict | None:
        self.conn.execute(
            "UPDATE turns SET status='answered', reply=?, error='', updated_at=? WHERE id=?",
            (str(reply or ""), self.now_iso(), turn_id),
        )
        row = self.conn.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
        return dict(row) if row is not None else None

    def set_turn_recall(self, turn_id: str, recall_meta: dict[str, Any]) -> None:
        if not turn_id:
            return
        self.conn.execute(
            "UPDATE turns SET recall_meta=?, updated_at=? WHERE id=?",
            (json.dumps(recall_meta or {}, ensure_ascii=False), self.now_iso(), turn_id),
        )

    def fail_turn(self, turn_id: str, error: str) -> dict | None:
        self.conn.execute(
            "UPDATE turns SET status='error', error=?, updated_at=? WHERE id=?",
            (str(error or "")[:2000], self.now_iso(), turn_id),
        )
        row = self.conn.execute("SELECT * FROM turns WHERE id=?", (turn_id,)).fetchone()
        return dict(row) if row is not None else None

    def get_turn(self, turn_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM turns WHERE id=?", (str(turn_id),)).fetchone()
        return dict(row) if row is not None else None

    def find_turn(self, chat: str, inbound_id: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM turns WHERE chat=? AND inbound_id=? ORDER BY created_at DESC LIMIT 1",
            (str(chat or "").strip() or "cli", str(inbound_id or "").strip()),
        ).fetchone()
        return dict(row) if row is not None else None

    def create_block(self, block_id: str, chat: str, started_at: str) -> dict:
        self.conn.execute(
            "INSERT INTO blocks (id, chat, started_at, last_at, message_ids, status, created_at)"
            " VALUES (?, ?, ?, ?, '', 'open', ?)"
            " ON CONFLICT(id) DO NOTHING",
            (block_id, chat, started_at, started_at, self.now_iso()),
        )
        row = self.conn.execute("SELECT * FROM blocks WHERE id=?", (block_id,)).fetchone()
        if row is None:
            raise RuntimeError(f"block missing after insert: {block_id}")
        return dict(row)

    def append_block_message(self, block_id: str, event_id: str, ts: str) -> None:
        row = self.conn.execute("SELECT message_ids FROM blocks WHERE id=?", (block_id,)).fetchone()
        ids = [x for x in (row["message_ids"] or "").split(",") if x]
        ids.append(event_id)
        self.conn.execute(
            "UPDATE blocks SET last_at=?, message_ids=? WHERE id=?",
            (ts, ",".join(ids), block_id),
        )

    def close_block(self, block_id: str) -> list[dict]:
        cur = self.conn.execute(
            "UPDATE blocks SET status='closed' WHERE id=? AND status='open'", (block_id,)
        )
        if cur.rowcount == 0:
            return []
        ids = [
            x
            for x in (
                self.conn.execute("SELECT message_ids FROM blocks WHERE id=?", (block_id,)).fetchone()[
                    "message_ids"
                ]
                or ""
            ).split(",")
            if x
        ]
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT * FROM raw_events WHERE id IN ({marks}) ORDER BY ts ASC", ids
        ).fetchall()
        return [dict(r) for r in rows]

    def open_blocks(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM blocks WHERE status='open' ORDER BY last_at DESC").fetchall()
        return [dict(r) for r in rows]

    def stale_open_blocks(self, max_gap_seconds: int = 1200) -> list[dict]:
        return [block for block, _ in self.blocks_to_close(max_gap_seconds)]

    def blocks_to_close(
        self,
        max_gap_seconds: int = 1200,
        *,
        max_messages: int = 0,
        max_span_minutes: int = 0,
    ) -> list[tuple[dict, str]]:
        from datetime import datetime
        from .config import now

        busy = self._chats_with_running_turns()
        out: list[tuple[dict, str]] = []
        for row in self.conn.execute("SELECT * FROM blocks WHERE status='open'").fetchall():
            if row["chat"] in busy:
                continue
            try:
                age = (now() - datetime.fromisoformat(row["last_at"])).total_seconds()
            except ValueError:
                age = 0
            try:
                span = (now() - datetime.fromisoformat(row["started_at"])).total_seconds()
            except ValueError:
                span = 0
            count = len([x for x in (row["message_ids"] or "").split(",") if x])
            if age > max_gap_seconds:
                out.append((dict(row), "idle"))
            elif max_messages and count >= max_messages:
                out.append((dict(row), "max_messages"))
            elif max_span_minutes and span >= max_span_minutes * 60:
                out.append((dict(row), "max_span"))
        return out

    def _chats_with_running_turns(self, *, max_age_seconds: int = 7200) -> set[str]:
        from datetime import datetime
        from .config import now

        busy: set[str] = set()
        for row in self.conn.execute("SELECT chat, created_at FROM turns WHERE status='running'").fetchall():
            try:
                age = (now() - datetime.fromisoformat(row["created_at"])).total_seconds()
            except ValueError:
                age = 0
            if age <= max_age_seconds:
                busy.add(row["chat"])
        return busy

    def seed(self, episodes: Iterable[Episode]) -> tuple[int, int]:
        added = skipped = 0
        for ep in episodes:
            if self.insert_episode(ep):
                added += 1
            else:
                skipped += 1
        return added, skipped

    def list_episodes(
        self, limit: int = 50, kind: str | None = None, *, include_retracted: bool = False
    ) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        gate = "" if include_retracted else f" AND {NOT_RETRACTED}"
        if kind:
            rows = self.conn.execute(
                "SELECT id, ts, kind, owner, source, confidence, title, body, tags, anchors, "
                "CASE WHEN block_id='' THEN 1 ELSE 0 END AS legacy, "
                "block_id, chat, started_at, ended_at, message_ids, media_refs, "
                "subjective_thought, meters_snapshot, reconciliation_log, narrative_summary, "
                "situation_class, start_msg_id, end_msg_id"
                f" FROM episodes WHERE kind=?{gate} ORDER BY ts DESC LIMIT ?",
                (kind, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT id, ts, kind, owner, source, confidence, title, body, tags, anchors, "
                "CASE WHEN block_id='' THEN 1 ELSE 0 END AS legacy, "
                "block_id, chat, started_at, ended_at, message_ids, media_refs, "
                "subjective_thought, meters_snapshot, reconciliation_log, narrative_summary, "
                "situation_class, start_msg_id, end_msg_id"
                f" FROM episodes WHERE 1=1{gate} ORDER BY ts DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = [dict(r) for r in rows]
        forgotten = self.forgotten_map([str(r["id"]) for r in items])
        return [self.redact_episode(r, forgotten.get(str(r["id"]))) for r in items]

    def superseded_map(self, episode_ids: Iterable[str]) -> dict[str, str]:
        ids = [str(i) for i in episode_ids if i]
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            "SELECT id, json_extract(reconciliation_log,'$.supersedes') AS supersedes"
            " FROM episodes WHERE json_valid(reconciliation_log)"
            f" AND json_extract(reconciliation_log,'$.supersedes') IN ({marks})"
            " ORDER BY ts ASC",
            ids,
        ).fetchall()
        return {str(r["supersedes"]): str(r["id"]) for r in rows}

    def search_episodes(
        self, query: str, limit: int = 20, *, expand: bool = False, max_extra: int = 3
    ) -> list[dict]:
        terms = expand_terms(query)
        if not terms:
            return []
        limit = max(1, min(int(limit), 100))
        fetch_limit = min(max(limit * 5, 50), 500)
        where = "(" + " OR ".join(
            "(title LIKE ? OR body LIKE ? OR tags LIKE ? OR anchors LIKE ?)" for _ in terms
        ) + ") OR id = ?"
        params: list[Any] = []
        for term in terms:
            q = f"%{term}%"
            params.extend((q, q, q, q))
        params.append(query.strip())
        exact = f"%{query.strip()}%"
        params.extend((exact, exact, exact, exact))
        params.append(fetch_limit)
        rows = self.conn.execute(
            "SELECT id, ts, kind, owner, source, confidence, title, body, tags, anchors, "
            "block_id, chat, started_at, ended_at, message_ids, media_refs, "
            "subjective_thought, meters_snapshot, reconciliation_log, narrative_summary, "
            "situation_class, start_msg_id, end_msg_id"
            f" FROM episodes WHERE ({where}) AND {NOT_RETRACTED}"
            " ORDER BY CASE WHEN title LIKE ? OR body LIKE ? OR tags LIKE ? OR anchors LIKE ?"
            " THEN 0 ELSE 1 END, ts DESC LIMIT ?",
            params,
        ).fetchall()
        out: list[dict] = []
        forgotten = self.forgotten_map([str(r["id"]) for r in rows])
        for row in rows:
            d = self.redact_episode(dict(row), forgotten.get(str(row["id"])))
            haystack = " ".join(
                str(d.get(key) or "") for key in ("id", "title", "body", "tags", "anchors")
            )
            if any(contains(haystack, term) for term in terms) or d.get("id") == query.strip():
                out.append(d)
        results = self.read_gate(out)[:limit]
        if not expand or not results or max_extra <= 0:
            return results
        added = 0
        for neighbour in self.expand_related([str(r["id"]) for r in results], max_extra=max_extra):
            if added >= max_extra:
                break
            row = self.get_episode(neighbour["episode_id"])
            if not row or any(r["id"] == row["id"] for r in results):
                continue
            if not self.read_gate([row]):
                continue
            row["via"] = {
                "episode_id": neighbour.get("via_episode_id", ""),
                "relation": neighbour.get("relation", ""),
                "score": neighbour.get("score", 0.0),
            }
            results.append(row)
            added += 1
        return results

    def expand_related(
        self, episode_ids: list[str], *, max_extra: int = 3, min_score: float = 0.5
    ) -> list[dict]:
        if not episode_ids:
            return []
        try:
            from episoda.links import expand as expand_links
        except Exception:
            return []
        try:
            neighbours = expand_links(
                self, list(episode_ids), max_extra=max_extra, min_score=min_score
            )
        except Exception:
            return []
        if not neighbours:
            return []
        gone = self.retracted_ids([n.get("episode_id", "") for n in neighbours])
        return [n for n in neighbours if n.get("episode_id") not in gone]

    def _rows_for_ids(
        self, episode_ids: Iterable[str], *, fields: str, scope: str, params: tuple
    ) -> list:
        ids: list[str] = []
        seen: set[str] = set()
        for value in episode_ids or ():
            episode_id = str(value or "").strip()
            if episode_id and episode_id not in seen:
                seen.add(episode_id)
                ids.append(episode_id)
        out: list = []
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            marks = ",".join("?" for _ in chunk)
            out.extend(
                self.conn.execute(
                    f"SELECT {fields} FROM episodes WHERE id IN ({marks})"
                    f" AND {NOT_RETRACTED} AND {NOT_FORGOTTEN}"
                    + (f" AND {scope}" if scope else ""),
                    (*chunk, *params),
                ).fetchall()
            )
        return out

    def fts_recall(
        self,
        query: str,
        *,
        chat: str = "",
        limit: int = 40,
        include_unapproved: bool = False,
    ) -> list[tuple[str, float]]:
        if not getattr(self, "_fts_enabled", False):
            return []
        match_expr, query_tokens = _fts_query_expr(query)
        if not match_expr or not query_tokens:
            return []
        cap = max(1, min(int(limit or 40), 200))
        prefetch = min(max(cap * 3, 40), 500)
        scope_sql = " AND (e.chat = ? OR e.chat = '')" if chat else ""
        params: tuple[Any, ...] = (match_expr, chat, prefetch) if chat else (match_expr, prefetch)
        not_retracted_e = NOT_RETRACTED.replace("id NOT IN", "e.id NOT IN", 1)
        not_forgotten_e = NOT_FORGOTTEN.replace("id NOT IN", "e.id NOT IN", 1)
        try:
            rows = self.conn.execute(
                "SELECT f.episode_id AS id, e.kind, e.title, e.narrative_summary,"
                " e.body, e.tags, e.anchors,"
                " -bm25(episodes_fts, 0.0, 3.0, 2.0, 1.0, 2.0, 3.5) AS bm25_score"
                " FROM episodes_fts f"
                " JOIN episodes e ON e.id = f.episode_id"
                " WHERE episodes_fts MATCH ?"
                f" AND {not_retracted_e} AND {not_forgotten_e}"
                + scope_sql
                + " ORDER BY bm25_score DESC, f.episode_id ASC LIMIT ?",
                params,
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        if not rows:
            return []
        items = [dict(r) for r in rows]
        ids = [str(r["id"]) for r in items]
        reviews = self.latest_reviews(ids)
        superseded = self.superseded_map(ids)
        out: list[tuple[str, float]] = []
        for item in items:
            eid = str(item["id"])
            decision = str((reviews.get(eid) or {}).get("decision") or "")
            if not episode_readable(item, decision, superseded.get(eid, "")):
                continue
            if (
                not include_unapproved
                and decision not in ("approved", "provisional")
                and str(item.get("kind") or "") not in PINNED_KINDS
            ):
                continue
            anchor_list = parse_anchors(item.get("anchors"))
            anchor_tokens = set(_fts_tokens(" ".join(anchor_list)))
            doc_tokens = (
                set(
                    _fts_tokens(
                        " ".join(
                            str(item.get(k) or "")
                            for k in ("title", "narrative_summary", "body", "tags")
                        )
                    )
                )
                | anchor_tokens
            )
            overlap = query_tokens & doc_tokens
            strong = (
                bool(overlap & anchor_tokens)
                or any(tok.isascii() and len(tok) >= 2 for tok in overlap)
                or len(overlap) >= 2
            )
            if not strong:
                continue
            out.append((eid, round(max(0.0001, float(item.get("bm25_score") or 0.0)), 4)))
            if len(out) >= cap:
                break
        return out

    def recall_candidates(
        self,
        chat: str = "",
        limit: int = 200,
        include_ids: Iterable[str] = (),
        include_unapproved: bool = False,
    ) -> list[dict]:
        """Fetch gated recall candidates scoped to ``chat`` plus unscoped rows."""
        limit = max(1, min(int(limit), 1000))
        fields = "id, ts, started_at, ended_at, kind, title, body, tags, anchors, narrative_summary, situation_class"
        scope = "(chat=? OR chat='')" if chat else ""
        params: tuple = (chat,) if chat else ()
        marks = ",".join("?" for _ in PINNED_KINDS)
        pinned = self.conn.execute(
            f"SELECT {fields} FROM episodes WHERE kind IN ({marks})"
            f" AND {NOT_RETRACTED} AND {NOT_FORGOTTEN}"
            + (f" AND {scope}" if scope else "")
            + " ORDER BY ts DESC LIMIT 200",
            (*PINNED_KINDS, *params),
        ).fetchall()
        rows = self.conn.execute(
            f"SELECT {fields} FROM episodes"
            + (
                f" WHERE {scope} AND {NOT_RETRACTED} AND {NOT_FORGOTTEN}"
                if scope
                else f" WHERE {NOT_RETRACTED} AND {NOT_FORGOTTEN}"
            )
            + f" AND kind NOT IN ({marks})"
            + " ORDER BY ts DESC LIMIT ?",
            (*params, *PINNED_KINDS, limit),
        ).fetchall()
        extra_rows = self._rows_for_ids(include_ids, fields=fields, scope=scope, params=params)
        if not rows and not pinned and not extra_rows:
            return []

        merged: list[dict] = list(rows)
        seen = {str(row["id"]) for row in merged}
        for row in list(pinned) + list(extra_rows):
            if str(row["id"]) not in seen:
                seen.add(str(row["id"]))
                merged.append(row)

        ids = [str(row["id"]) for row in merged]
        wanted = set(ids)
        reviews: dict[str, str | None] = {}
        for offset in range(0, len(ids), 500):
            chunk = ids[offset : offset + 500]
            marks = ",".join("?" for _ in chunk)
            for review in self.conn.execute(
                f"SELECT episode_id, decision FROM episode_reviews"
                f" WHERE episode_id IN ({marks})"
                " ORDER BY episode_id ASC, created_at DESC, rowid DESC",
                chunk,
            ):
                reviews.setdefault(str(review["episode_id"]), review["decision"])

        superseded: dict[str, str] = {}
        for link in self.conn.execute(
            "SELECT id, json_extract(reconciliation_log,'$.supersedes') AS target"
            " FROM episodes WHERE json_valid(reconciliation_log)"
            " AND json_extract(reconciliation_log,'$.supersedes') IS NOT NULL"
            " ORDER BY ts DESC, rowid DESC"
        ):
            target = link["target"]
            if target in wanted:
                superseded.setdefault(str(target), str(link["id"]))

        out: list[dict] = []
        for row in merged:
            item = dict(row)
            item["review_decision"] = reviews.get(str(item["id"]))
            item["review_status"] = item["review_decision"] or "unreviewed"
            item["superseded_by"] = superseded.get(str(item["id"]))
            if (
                not include_unapproved
                and item["review_decision"] not in ("approved", "provisional")
                and str(item.get("kind") or "") not in PINNED_KINDS
            ):
                continue
            out.append(item)
        return out

    # --- claims / meters / control ------------------------------------
    def claims_for_episodes(self, episode_ids: Iterable[str]) -> list[dict]:
        ids = [str(i) for i in episode_ids if i]
        if not ids:
            return []
        forgotten = self.forgotten_map(ids)
        ids = [i for i in ids if i not in forgotten]
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        rows = self.conn.execute(
            f"SELECT l.episode_id, c.id, c.text, c.situation_class, c.confidence"
            f" FROM episode_claim_links l JOIN claims c ON c.id=l.claim_id"
            f" WHERE l.episode_id IN ({marks}) ORDER BY c.created_at ASC",
            ids,
        ).fetchall()
        return [dict(r) for r in rows]

    def insert_claim(
        self,
        claim_id: str,
        text: str,
        *,
        situation_class: str = "",
        confidence: str = "observed",
        source_message_id: str = "",
        supersedes: str = "",
    ) -> bool:
        try:
            self.conn.execute(
                "INSERT INTO claims (id, text, situation_class, confidence, source_message_id,"
                " supersedes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (claim_id, text, situation_class, confidence, source_message_id, supersedes, self.now_iso()),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def link_claim(self, episode_id: str, claim_id: str) -> bool:
        try:
            self.conn.execute(
                "INSERT INTO episode_claim_links (episode_id, claim_id, created_at) VALUES (?, ?, ?)",
                (episode_id, claim_id, self.now_iso()),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def meters(self) -> dict:
        row = self.conn.execute("SELECT * FROM meters WHERE id=1").fetchone()
        if row is not None:
            return dict(row)
        observed = self.kv_get("meters")
        if isinstance(observed, dict) and observed:
            return observed
        return {"source": "unobserved"}

    def set_meters(
        self,
        *,
        closeness: float,
        safety: float,
        confusion: float,
        energy: float,
        source: str = "observed",
    ) -> None:
        self.conn.execute(
            "INSERT INTO meters (id, closeness, safety, confusion, energy, source, updated_at)"
            " VALUES (1, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET closeness=excluded.closeness,"
            " safety=excluded.safety, confusion=excluded.confusion,"
            " energy=excluded.energy, source=excluded.source, updated_at=excluded.updated_at",
            (float(closeness), float(safety), float(confusion), float(energy), source, self.now_iso()),
        )

    def count_episodes(self, since: str | None = None) -> int:
        if since:
            row = self.conn.execute("SELECT COUNT(*) AS n FROM episodes WHERE ts >= ?", (since,)).fetchone()
        else:
            row = self.conn.execute("SELECT COUNT(*) AS n FROM episodes").fetchone()
        return int(row["n"])

    def record_signal(
        self, chat: str, is_group: bool, addressed: bool, action: str, tone: str, reason: str
    ) -> None:
        self.conn.execute(
            "INSERT INTO signals (ts, chat, is_group, addressed, action, tone, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (self.now_iso(), chat, int(is_group), int(addressed), action, tone, reason),
        )

    def record_provenance(self, chat: str, source: str, digest: str, excerpt: str = "") -> None:
        self.conn.execute(
            "INSERT INTO provenance (ts, chat, source, digest, excerpt) VALUES (?, ?, ?, ?, ?)",
            (self.now_iso(), chat, source, digest, excerpt[:500]),
        )

    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def kv_set(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO kv (key, value, updated_at) VALUES (?, ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), self.now_iso()),
        )

    def kv_delete(self, key: str) -> None:
        self.conn.execute("DELETE FROM kv WHERE key=?", (key,))

    def append_control(
        self,
        actor: str = "episoda",
        action: str = "",
        reason: str = "",
        payload: dict | None = None,
        *,
        detail: dict | None = None,
        ts: str | None = None,
    ) -> None:
        final_payload = detail if detail is not None else payload
        if not reason and isinstance(final_payload, dict):
            reason = str(final_payload.get("summary") or final_payload.get("status") or "")[:300]
        self.conn.execute(
            "INSERT INTO control_events (ts, actor, action, reason, payload) VALUES (?, ?, ?, ?, ?)",
            (ts or self.now_iso(), actor, action, reason, json.dumps(final_payload or {}, ensure_ascii=False)),
        )

    def control_events_since(self, since: str, *, limit: int = 5000) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, ts, actor, action, reason, payload FROM control_events"
            " WHERE ts >= ? ORDER BY id DESC LIMIT ?",
            (str(since), max(1, int(limit))),
        ).fetchall()
        return [dict(r) for r in rows]

    def control_events(self, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, ts, actor, action, reason, payload FROM control_events ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
        return [dict(r) for r in rows]

    def last_control(self) -> dict | None:
        row = self.conn.execute(
            "SELECT ts, actor, action, reason FROM control_events ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def get_rolling_memory(self, session: str) -> dict[str, Any] | None:
        if not session:
            return None
        row = self.conn.execute(
            "SELECT session, chat, is_group, version, covered_until_ts,"
            " covered_until_msg_id, state_json, summary_md, updated_at"
            " FROM rolling_memories WHERE session = ?",
            (str(session),),
        ).fetchone()
        return dict(row) if row else None

    def upsert_rolling_memory(
        self,
        *,
        session: str,
        chat: str = "",
        is_group: bool = False,
        version: int = 1,
        covered_until_ts: str = "",
        covered_until_msg_id: str = "",
        state_json: dict[str, Any] | str = "{}",
        summary_md: str = "",
        updated_at: str = "",
    ) -> None:
        raw_state = state_json if isinstance(state_json, str) else json.dumps(state_json, ensure_ascii=False)
        stamp = str(updated_at or self.now_iso())
        self.conn.execute(
            "INSERT INTO rolling_memories"
            " (session, chat, is_group, version, covered_until_ts, covered_until_msg_id,"
            "  state_json, summary_md, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(session) DO UPDATE SET"
            " chat=excluded.chat, is_group=excluded.is_group, version=excluded.version,"
            " covered_until_ts=excluded.covered_until_ts,"
            " covered_until_msg_id=excluded.covered_until_msg_id,"
            " state_json=excluded.state_json, summary_md=excluded.summary_md,"
            " updated_at=excluded.updated_at",
            (
                str(session),
                str(chat or ""),
                int(bool(is_group)),
                int(version),
                str(covered_until_ts or ""),
                str(covered_until_msg_id or ""),
                raw_state,
                str(summary_md or "")[:900],
                stamp,
            ),
        )

    def metrics(self) -> dict:
        total = self.count_episodes()
        since = self.now_iso(hours=24)
        ep24 = self.count_episodes(since=since)
        by_kind = {
            r["kind"]: r["n"]
            for r in self.conn.execute("SELECT kind, COUNT(*) AS n FROM episodes GROUP BY kind").fetchall()
        }
        retracted = len(self.retracted_ids())
        return {
            "episodes": total,
            "episodes_24h": ep24,
            "episodes_by_kind": by_kind,
            "retracted": retracted,
        }

    def now_iso(self, hours: int = 0) -> str:
        from datetime import timedelta
        from .config import iso, now

        return iso(now() - timedelta(hours=hours))

    def ping(self) -> bool:
        try:
            self.conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False
