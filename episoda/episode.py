"""Episode, RawEvent, and Block data models."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .config import ROOT

EPISODE_DIR = ROOT / "episodes"


def parse_anchors(raw: Any, *, limit: int = 24, max_chars: int = 80) -> tuple[str, ...]:
    """Normalise bilingual retrieval anchors from JSON text, sequence, or CSV."""
    if raw is None:
        return ()
    items: Iterable[Any]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return ()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                items = parsed if isinstance(parsed, list) else ()
            except json.JSONDecodeError:
                items = ()
        else:
            items = text.split(",")
    elif isinstance(raw, Iterable):
        items = raw
    else:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item is None or isinstance(item, (dict, list, tuple)):
            continue
        clean = " ".join(str(item).strip().split())
        if not clean:
            continue
        if max_chars > 0 and len(clean) > max_chars:
            clean = clean[:max_chars].rstrip()
        key = clean.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
        if limit > 0 and len(out) >= limit:
            break
    return tuple(out)


@dataclass(frozen=True)
class Episode:
    """One subjective conversation block or curated memory unit."""

    id: str
    kind: str
    owner: str
    ts: str
    source: str
    confidence: str
    title: str
    body: str
    tags: tuple[str, ...] = field(default_factory=tuple)
    block_id: str = ""
    chat: str = ""
    started_at: str = ""
    ended_at: str = ""
    message_ids: tuple[str, ...] = field(default_factory=tuple)
    media_refs: tuple[dict, ...] = field(default_factory=tuple)
    subjective_thought: str = ""
    meters_snapshot: dict = field(default_factory=dict)
    reconciliation_log: dict = field(default_factory=dict)
    narrative_summary: str = ""
    situation_class: str = ""
    start_msg_id: str = ""
    end_msg_id: str = ""
    anchors: tuple[str, ...] = field(default_factory=tuple)

    def as_row(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "owner": self.owner,
            "ts": self.ts,
            "source": self.source,
            "confidence": self.confidence,
            "title": self.title,
            "body": self.body,
            "tags": ",".join(self.tags),
            "block_id": self.block_id,
            "chat": self.chat,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "message_ids": ",".join(self.message_ids),
            "media_refs": json.dumps(list(self.media_refs), ensure_ascii=False),
            "subjective_thought": self.subjective_thought,
            "meters_snapshot": json.dumps(self.meters_snapshot, ensure_ascii=False),
            "reconciliation_log": json.dumps(self.reconciliation_log, ensure_ascii=False),
            "narrative_summary": self.narrative_summary,
            "situation_class": self.situation_class,
            "start_msg_id": self.start_msg_id,
            "end_msg_id": self.end_msg_id,
            "anchors": json.dumps(list(parse_anchors(self.anchors)), ensure_ascii=False),
        }


@dataclass(frozen=True)
class RawEvent:
    """Canonical inbound/outbound message fact referenced by Episodes."""

    id: str
    ts: str
    chat: str
    source: str
    message_id: str
    sender: str
    direction: str
    kind: str
    body: str
    media: tuple[dict, ...] = field(default_factory=tuple)
    reply_to_message_id: str = ""
    reply_to_meta: dict = field(default_factory=dict)
    sender_name: str = ""
    chat_name: str = ""

    def as_row(self) -> dict:
        return {
            "id": self.id,
            "ts": self.ts,
            "chat": self.chat,
            "source": self.source,
            "message_id": self.message_id,
            "sender": self.sender,
            "direction": self.direction,
            "kind": self.kind,
            "body": self.body,
            "media": json.dumps(list(self.media), ensure_ascii=False),
            "reply_to_message_id": self.reply_to_message_id,
            "reply_to_meta": json.dumps(self.reply_to_meta or {}, ensure_ascii=False),
            "sender_name": self.sender_name,
            "chat_name": self.chat_name,
        }


@dataclass(frozen=True)
class Block:
    id: str
    chat: str
    started_at: str
    last_at: str
    message_ids: tuple[str, ...]
    status: str = "open"

    def as_row(self) -> dict:
        return {
            "id": self.id,
            "chat": self.chat,
            "started_at": self.started_at,
            "last_at": self.last_at,
            "message_ids": list(self.message_ids),
            "status": self.status,
        }


def _parse_scalar(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    return raw


def parse_episode(text: str) -> Episode:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("episode must start with --- front matter")
    meta: dict[str, str] = {}
    end = None
    for i in range(1, len(lines)):
        line = lines[i]
        if line.strip() == "---":
            end = i
            break
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"invalid front matter line: {line!r}")
        key, val = line.split(":", 1)
        meta[key.strip()] = _parse_scalar(val)
    if end is None:
        raise ValueError("unterminated front matter")
    body = "\n".join(lines[end + 1 :]).strip()
    tags_raw = meta.get("tags", "")
    tags = tuple(t.strip() for t in tags_raw.split(",") if t.strip())
    required = ("id", "kind", "owner", "ts", "source", "confidence", "title")
    missing = [k for k in required if not meta.get(k)]
    if missing:
        raise ValueError(f"missing front matter keys: {missing}")
    return Episode(
        id=meta["id"],
        kind=meta["kind"],
        owner=meta["owner"],
        ts=meta["ts"],
        source=meta["source"],
        confidence=meta["confidence"],
        title=meta["title"],
        body=body,
        tags=tags,
        situation_class=meta.get("situation_class", ""),
        anchors=parse_anchors(meta.get("anchors", "")),
    )


def load_dir(path: Path) -> Iterable[Episode]:
    if not path.exists():
        return []
    return [parse_episode(p.read_text(encoding="utf-8")) for p in sorted(path.glob("*.md"))]
