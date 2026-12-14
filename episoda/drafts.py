"""Canonical checksum helpers for reviewed Episode drafts."""
from __future__ import annotations

import hashlib
import json
from typing import Any


class DraftChecksumError(ValueError):
    """Raised when a draft's expected checksum is missing or does not match."""


def parse_message_ids(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    if not value:
        return []
    return [part for part in str(value).split(",") if part]


def draft_checksum(draft: dict[str, Any]) -> str:
    """Stable SHA-256 checksum of the reviewed content that becomes an Episode."""
    canonical = {
        "id": draft.get("id", ""),
        "chat": draft.get("chat", ""),
        "window_start": draft.get("window_start", ""),
        "window_end": draft.get("window_end", ""),
        "message_ids": parse_message_ids(draft.get("message_ids")),
        "payload": draft.get("payload") or {},
    }
    if draft.get("promotion"):
        canonical["promotion"] = draft["promotion"]
    blob = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
