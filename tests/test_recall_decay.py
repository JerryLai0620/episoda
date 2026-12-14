"""Unit tests for bounded exponential read-time decay and protected exemption."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from episoda.episode import Episode
from episoda.minimal.hybrid import hybrid_recall
from episoda.minimal.recall import (
    DECAY_FLOOR,
    DECAY_HALF_LIFE_DAYS,
    read_time_decay,
    recall,
)
from episoda.store import Store

_NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


def _iso_days_ago(days: float) -> str:
    return (_NOW - timedelta(days=days)).isoformat()


def _make_row(
    ep_id: str,
    *,
    days_ago: float | None = 0.0,
    kind: str = "note",
    tags: str = "work",
    protected: bool = False,
    title: str = "Deploy pipeline checklist",
    body: str = "Standard deploy pipeline notes for server rollout.",
) -> dict:
    row: dict = {
        "id": ep_id,
        "kind": kind,
        "title": title,
        "body": body,
        "tags": tags,
        "situation_class": "工作",
        "review_decision": "approved",
    }
    if days_ago is not None:
        row["ts"] = _iso_days_ago(days_ago)
    if protected:
        row["protected"] = True
    return row


def test_new_memory_ranks_above_old_memory_in_hybrid_fusion() -> None:
    old_row = _make_row("ep_a_old_90d", days_ago=90.0)
    new_row = _make_row("ep_z_new_0d", days_ago=0.0)
    vectors = {"ep_a_old_90d": [1.0, 0.0], "ep_z_new_0d": [1.0, 0.0]}
    hits = recall(
        [old_row, new_row],
        "deploy pipeline rollout",
        vectors=vectors,
        query_vec=[1.0, 0.0],
        now=_NOW,
        decay_half_life_days=45.0,
        decay_floor=0.35,
    )
    assert [h.episode_id for h in hits] == ["ep_z_new_0d", "ep_a_old_90d"]
    assert hits[0].fused > hits[1].fused


def test_new_memory_ranks_above_old_memory_in_hybrid_recall_store(tmp_path: Path) -> None:
    store = Store(tmp_path / "memory.db")
    try:
        for ep_id, days in (("ep_a_old", 90.0), ("ep_z_new", 0.0)):
            store.insert_episode(
                Episode(
                    id=ep_id,
                    kind="note",
                    owner="owner",
                    ts=_iso_days_ago(days),
                    source="test",
                    confidence="reviewed",
                    title="Deploy checklist alpha",
                    body="Deploy checklist alpha procedure for release.",
                    tags=("work",),
                    situation_class="工作",
                )
            )
            store.insert_episode_review(f"rev_{ep_id}", ep_id, "approved", note="ok", reviewer="test")

        hits = hybrid_recall(
            store,
            "Deploy checklist alpha",
            limit=2,
            fts_hits=[("ep_a_old", 1.0), ("ep_z_new", 1.0)],
            now=_NOW,
        )
        assert [h.episode_id for h in hits] == ["ep_z_new", "ep_a_old"]
        assert hits[0].fused > hits[1].fused
    finally:
        store.close()


def test_very_old_memory_approaches_floor_and_never_zeroes() -> None:
    ancient_row = _make_row("ep_ancient", days_ago=1000.0)
    w = read_time_decay(ancient_row, now=_NOW, half_life_days=45.0, floor=0.35)
    assert w >= 0.35
    assert w == pytest.approx(0.35, abs=1e-4)

    half_row = _make_row("ep_half", days_ago=DECAY_HALF_LIFE_DAYS)
    w_half = read_time_decay(half_row, now=_NOW)
    expected_half = DECAY_FLOOR + (1.0 - DECAY_FLOOR) * 0.5
    assert w_half == pytest.approx(expected_half, rel=1e-6)


@pytest.mark.parametrize(
    "row",
    [
        _make_row("ep_prot_flag", days_ago=120.0, protected=True),
        _make_row("ep_prot_tag", days_ago=120.0, tags="work,protected"),
        _make_row("ep_prot_soul", days_ago=365.0, kind="soul"),
        _make_row("ep_prot_decision", days_ago=180.0, kind="decision"),
        _make_row("ep_prot_owner", days_ago=200.0, kind="owner_profile"),
        _make_row("ep_prot_policy", days_ago=200.0, kind="policy"),
    ],
)
def test_protected_episodes_exempt_from_decay(row: dict) -> None:
    assert read_time_decay(row, now=_NOW, half_life_days=45.0, floor=0.35) == 1.0


def test_protected_old_episode_beats_decayed_unprotected_episode() -> None:
    old_unprotected = _make_row("ep_a_old_normal", days_ago=90.0)
    old_protected = _make_row("ep_z_old_protected", days_ago=90.0, protected=True)
    vectors = {"ep_a_old_normal": [1.0, 0.0], "ep_z_old_protected": [1.0, 0.0]}
    hits = recall(
        [old_unprotected, old_protected],
        "deploy pipeline rollout",
        vectors=vectors,
        query_vec=[1.0, 0.0],
        now=_NOW,
    )
    assert [h.episode_id for h in hits] == ["ep_z_old_protected", "ep_a_old_normal"]
    assert hits[0].fused > hits[1].fused


def test_missing_or_malformed_timestamp_returns_one() -> None:
    assert read_time_decay({"id": "ep_no_ts"}, now=_NOW) == 1.0
    assert read_time_decay({"id": "ep_empty_ts", "ts": ""}, now=_NOW) == 1.0
    assert read_time_decay({"id": "ep_bad_ts", "ts": "not-a-timestamp"}, now=_NOW) == 1.0
    assert read_time_decay({"id": "ep_bad_created", "created_at": "???"}, now=_NOW) == 1.0


def test_non_positive_half_life_disables_decay() -> None:
    old_row = _make_row("ep_old", days_ago=365.0)
    assert read_time_decay(old_row, now=_NOW, half_life_days=0.0) == 1.0
    assert read_time_decay(old_row, now=_NOW, half_life_days=-10.0) == 1.0
