"""Example 03: Group speaker attribution and cross-chat isolation (Vera, Chuck, Dave)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from episoda import Stance, Store, hybrid_recall, render_body
from episoda.attribution import speaker_claims_problem, speaker_tags
from episoda.critic import GATE_NAMES, coerce_assessment, decide, signals_from_transcript

TRANSCRIPT = (
    "[2026-12-10T19:00:00Z] in Vera: 我訂好了週末的抹茶千層蛋糕。\n"
    "[2026-12-10T19:01:00Z] in Dave: 我明天去把車險續約並順便洗車。"
)


def main() -> None:
    store = Store(":memory:")
    stance = Stance(store, actor="owner")
    try:
        # 1) Catch misattributed speakers before persistence.
        bad_draft = {"speakers": [{"name": "Vera", "said": "車險續約並順便洗車"}, {"name": "Dave", "said": "抹茶千層蛋糕"}]}
        mismatch = speaker_claims_problem(bad_draft, TRANSCRIPT)
        assert mismatch, "Expected attribution check to catch swapped speaker claims"
        verdict = decide(
            coerce_assessment({"topic": "routine_fact", "reason_code": "routine", "confidence": 0.9, "gates": {g: True for g in GATE_NAMES}, "attribution_conflict": True}),
            signals_from_transcript(TRANSCRIPT, group=True),
        )
        assert verdict.disposition == "human"
        print(f"[1] Caught misattribution: {mismatch} -> Critic={verdict.disposition}")

        # 2) Store properly attributed family-group Episode.
        ep_group = stance.remember(
            title="家庭群組週末分工：Vera 訂蛋糕、Dave 辦車險",
            body=render_body(content="Vera 負責訂購抹茶千層蛋糕；Dave 負責車險續約與洗車。", thread="家庭群組週末安排", understanding="兩人分工明確，沒有重疊或混淆。", response="記錄各自負責事項並保持發言人歸屬清楚。"),
            kind="curated", chat="family-group", tags=speaker_tags(TRANSCRIPT) + ("family",),
            anchors=("Vera", "Dave", "抹茶千層蛋糕", "車險"),
            narrative_summary="在 family-group 中，Vera 訂了抹茶千層蛋糕，Dave 處理車險續約。", subjective_thought="嚴格區分 Vera 與 Dave 的發言歸屬。", situation_class="工作",
        )
        stance.review_episode(ep_group.id, "approved", note="Verified speaker attribution", reviewer="owner")

        # 3) Store Chuck's private DM secret in dm-chuck.
        ep_dm = stance.remember(
            title="Chuck 私聊秘密：Vera 驚喜生日派對",
            body=render_body(content="Chuck 在私聊透露正在幫 Vera 準備驚喜生日派對，已預約秘密場地。", thread="dm-chuck 私人籌備", understanding="這是僅限 dm-chuck 的私人計畫，不得外洩至 family-group。", response="協助保密，僅在 dm-chuck 對話範圍內檢索。"),
            kind="curated", chat="dm-chuck", tags=("private", "surprise", "speaker:chuck"),
            anchors=("Vera", "Chuck", "驚喜生日派對", "birthday", "surprise"),
            narrative_summary="Chuck 正在幫 Vera 準備驚喜生日派對。", subjective_thought="跨對話嚴格隔離，避免劇透。", situation_class="邊界",
        )
        stance.review_episode(ep_dm.id, "approved", note="Private DM memory", reviewer="chuck")

        group_party_hits = hybrid_recall(store, "驚喜生日派對 surprise birthday Vera", chat="family-group", limit=5)
        assert all(h.episode_id != ep_dm.id for h in group_party_hits)
        dm_party_hits = hybrid_recall(store, "驚喜生日派對 surprise birthday Vera", chat="dm-chuck", limit=5)
        assert any(h.episode_id == ep_dm.id for h in dm_party_hits)
        group_attr_hits = hybrid_recall(store, "抹茶千層蛋糕 車險 Vera Dave", chat="family-group", limit=5)
        assert group_attr_hits and "Vera" in group_attr_hits[0].narrative and "Dave" in group_attr_hits[0].narrative

        print(f"[2] family-group attribution recall: {group_attr_hits[0].title}")
        print(f"[3] Cross-chat isolation: family-group secret hits={len([h for h in group_party_hits if h.episode_id == ep_dm.id])}, dm-chuck hits={len(dm_party_hits)}")
    finally:
        store.close()


if __name__ == "__main__":
    main()
