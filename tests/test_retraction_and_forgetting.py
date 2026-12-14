"""Unit tests for append-only ledger, retraction, supersession, and forgetting."""
from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from episoda.config import iso, now
from episoda.episode import Episode
from episoda.episode_format import render_body
from episoda.stance import Stance
from episoda.store import Store


def _curated(ep_id: str, title: str, content: str, *, supersedes: str = "") -> Episode:
    return Episode(
        id=ep_id,
        kind="curated",
        owner="owner",
        ts=iso(),
        source="test",
        confidence="confirmed",
        title=title,
        body=render_body(
            content=content,
            thread="unit-test",
            understanding="Verified test memory.",
            response="Stored cleanly.",
        ),
        tags=("test",),
        narrative_summary=content,
        subjective_thought="Test note.",
        situation_class="工作",
        reconciliation_log={"supersedes": supersedes} if supersedes else {},
    )


def test_episodes_and_retractions_are_append_only() -> None:
    store = Store(":memory:")
    try:
        ep = _curated("ep_1", "Immutable test", "Original content")
        assert store.insert_episode(ep)
        with pytest.raises(sqlite3.DatabaseError):
            store.conn.execute("UPDATE episodes SET body='tampered' WHERE id='ep_1'")
        with pytest.raises(sqlite3.DatabaseError):
            store.conn.execute("DELETE FROM episodes WHERE id='ep_1'")

        assert store.retract_episode("ep_1", "bad capture")
        assert not store.retract_episode("ep_1", "duplicate")
        with pytest.raises(sqlite3.DatabaseError):
            store.conn.execute("UPDATE episode_retractions SET reason='edit' WHERE episode_id='ep_1'")
        with pytest.raises(sqlite3.DatabaseError):
            store.conn.execute("DELETE FROM episode_retractions WHERE episode_id='ep_1'")
    finally:
        store.close()


def test_retraction_and_supersession_hide_from_read_paths() -> None:
    store = Store(":memory:")
    try:
        ep1 = _curated("ep_old", "Server Port", "Server port is 8080")
        ep2 = _curated("ep_new", "Server Port", "Server port is 9090", supersedes="ep_old")
        store.insert_episode(ep1)
        store.insert_episode(ep2)
        store.insert_episode_review("r1", "ep_old", "approved")
        store.insert_episode_review("r2", "ep_new", "approved")

        # Superseded episode is blocked by read_gate & recall_candidates
        cand_ids = [r["id"] for r in store.read_gate(store.recall_candidates())]
        assert "ep_new" in cand_ids
        assert "ep_old" not in cand_ids

        # Retraction hides from list/search/FTS while keeping get_episode auditable
        assert store.retract_episode("ep_old", "superseded")
        assert [r["id"] for r in store.list_episodes()] == ["ep_new"]
        assert [r["id"] for r in store.search_episodes("8080")] == []
        assert store.get_episode("ep_old") is not None
        assert "ep_old" in store.retracted_ids()
    finally:
        store.close()


def test_forgetting_quarantine_cancel_and_tombstone() -> None:
    store = Store(":memory:")
    stance = Stance(store, actor="owner")
    try:
        ep = _curated("ep_fgt", "Secret Note", "Temporary note to forget")
        store.insert_episode(ep)
        stance.review_episode("ep_fgt", "rejected", note="incorrect")

        # Quarantined immediately redacts get_episode and excludes from search
        redacted = store.get_episode("ep_fgt")
        assert redacted is not None and redacted["body"] == "[已遺忘]"
        assert store.search_episodes("Temporary") == []

        # Cancelling within grace restores visibility
        stance.review_episode("ep_fgt", "approved", note="restored")
        restored = store.get_episode("ep_fgt")
        assert restored is not None and "Temporary note" in restored["body"]

        # Reject again and advance clock past grace window -> tombstone applied
        stance.review_episode("ep_fgt", "rejected", note="permanently drop")
        future_iso = iso(now() + timedelta(days=10))
        assert store.apply_due_forgets(future_iso) == 1
        final_view = store.get_episode("ep_fgt")
        assert final_view is not None and final_view["forgotten"]["state"] == "applied"
        raw_audit = store.get_episode("ep_fgt", include_forgotten=True)
        assert raw_audit is not None and "Temporary note" in raw_audit["body"]
    finally:
        store.close()
