"""Example 01: Governed append-only ledger, Critic Gate, supersession, and retraction."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from episoda import Stance, Store, hybrid_recall, render_body
from episoda.critic import GATE_NAMES, coerce_assessment, decide, signals_from_transcript

ALL_GATES = {name: True for name in GATE_NAMES}


def main() -> None:
    store = Store(":memory:")
    stance = Stance(store, actor="owner")
    try:
        t1 = "[2026-12-01T09:00:00Z] in Alex: 週二早上十點在會議室 A 做架構評審，大家都確定可以。\n[2026-12-01T09:01:00Z] out Episoda: 收到，已記錄週二上午十點會議室 A。"
        v1 = decide(coerce_assessment({"topic": "routine_fact", "reason_code": "routine", "confidence": 0.90, "gates": ALL_GATES}), signals_from_transcript(t1))
        assert v1.disposition == "auto_approve"

        ep_old = stance.remember(
            title="架構評審時間：週二 10:00",
            body=render_body(content="架構評審定於週二早上十點會議室 A。", thread="每週評審排程", understanding="團隊已確認週二上午十點時段。", response="記錄該時段並提醒準備投影片。"),
            kind="curated", chat="team-sync", tags=v1.tags + ("schedule",), anchors=("架構評審", "會議室A", "review", "schedule"),
            narrative_summary="架構評審暫定週二 10:00 在會議室 A 舉行。", subjective_thought="時間已確認，可作為本週排程基準。", situation_class="工作",
        )
        stance.review_episode(ep_old.id, v1.review_decision, note=v1.note, reviewer="critic")
        print(f"[1] Critic={v1.disposition} -> stored {ep_old.id}")
        print(f"    Initial recall: {[h.title for h in hybrid_recall(store, '架構評審 時間', chat='team-sync')]}")

        t2 = "[2026-12-01T14:00:00Z] in Alex: 更正！架構評審改為週四下午三點會議室 B，週二取消。\n[2026-12-01T14:01:00Z] out Episoda: 了解，已收到改期通知。"
        v2 = decide(coerce_assessment({"topic": "routine_fact", "reason_code": "fact_conflict", "confidence": 0.92, "gates": ALL_GATES, "fact_conflict": True}), signals_from_transcript(t2), episode_text="更正：改為週四 15:00")
        assert v2.disposition == "human" and v2.review_decision == "needs_revision"
        print(f"[2] Correction Critic={v2.disposition} (reason={v2.reason_code})")

        ep_new = stance.remember(
            title="架構評審時間：改為週四 15:00",
            body=render_body(content="架構評審更正為週四下午三點會議室 B，原週二時段取消。", thread="每週評審排程", understanding="週二紀錄已過時，以週四下午三點為新真相。", response="以新紀錄取代舊排程，並撤回過時版本。"),
            kind="curated", chat="team-sync", tags=("schedule", "corrected"), anchors=("架構評審", "會議室B", "review", "schedule"),
            supersedes=ep_old.id, narrative_summary="架構評審改為週四 15:00 在會議室 B。", subjective_thought="已覆核更正內容，取代舊記憶。", situation_class="工作",
        )
        stance.review_episode(ep_new.id, "approved", note="Confirmed schedule update", reviewer="owner")
        stance.retract_episode(ep_old.id, reason=f"superseded by {ep_new.id}")

        hits = hybrid_recall(store, "架構評審 時間", chat="team-sync")
        assert [h.episode_id for h in hits] == [ep_new.id]
        print(f"[3] Post-retraction recall: {[h.title for h in hits]}")

        audit_old = store.get_episode(ep_old.id)
        retracted = store.retracted_map([ep_old.id])
        assert audit_old is not None and ep_old.id in retracted
        print(f"[4] Audit preserved: {audit_old['id']} | retracted_reason={retracted[ep_old.id]['reason']}")

        try:
            store.conn.execute("DELETE FROM episodes WHERE id=?", (ep_old.id,))
            raise AssertionError("Expected append-only trigger to reject DELETE")
        except sqlite3.DatabaseError as exc:
            print(f"[5] Append-only guard blocked mutation: {exc}")
    finally:
        store.close()


if __name__ == "__main__":
    main()
