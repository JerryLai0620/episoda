"""Configuration helpers and path defaults for Episoda."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("EPISODA_DATA", str(ROOT / ".episoda")))


def _default_db_path() -> Path:
    """Resolve the default SQLite path consistently across CLI and API."""
    env = os.environ.get("EPISODA_DB")
    if env:
        return Path(env).expanduser()
    home = Path(os.environ.get("EPISODA_HOME") or ".episoda").expanduser()
    try:
        cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
        raw = str((cfg.get("memory") or {}).get("db") or "").strip()
        if raw:
            path = Path(raw).expanduser()
            return path if path.is_absolute() else home / path
    except (OSError, ValueError):
        pass
    return home / "memory.db"


DB_PATH = _default_db_path()
TZ = ZoneInfo(os.environ.get("EPISODA_TZ", "UTC"))
ACTOR = os.environ.get("EPISODA_ACTOR", "owner")

NIGHTLY_START_HOUR = int(os.environ.get("EPISODA_NIGHTLY_START", "2"))
NIGHTLY_END_HOUR = int(os.environ.get("EPISODA_NIGHTLY_END", "5"))
FORGET_GRACE_DAYS = int(os.environ.get("EPISODA_FORGET_GRACE_DAYS", "7"))

SILENCE_REASONS = {
    "killed": "kill switch is engaged",
    "paused": "runtime is paused",
    "bulk_approval": "bulk-change approval is pending",
    "group_unaddressed": "group message not addressed to assistant",
    "ambient": "ambient message; no action requested",
}


def now() -> datetime:
    return datetime.now(TZ)


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


def parse_ts(value: object) -> datetime:
    """Parse an ISO timestamp; missing or malformed sorts as oldest."""
    text = str(value or "").strip()
    if not text:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    return parsed


def nightly(dt: datetime | None = None) -> bool:
    """True during the nightly consolidation window."""
    d = dt or now()
    h = d.hour
    if NIGHTLY_START_HOUR <= NIGHTLY_END_HOUR:
        return NIGHTLY_START_HOUR <= h < NIGHTLY_END_HOUR
    return h >= NIGHTLY_START_HOUR or h < NIGHTLY_END_HOUR


def ensure_dirs() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
