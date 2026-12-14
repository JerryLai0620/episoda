"""Example 02: Bounded read-time exponential decay and protected-memory exemption."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from episoda import Episode, Store, hybrid_recall, read_time_decay

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


def _insert(store: Store, *, ep_id: str, days_ago: float, kind: str, title: str, body: str, tags: tuple[str, ...]) -> None:
    ep = Episode(
        id=ep_id, kind=kind, owner="owner", ts=(NOW - timedelta(days=days_ago)).isoformat(),
        source="example", confidence="confirmed", title=title, body=body, tags=tags,
        chat="workspace", anchors=("deploy", "checklist", "發布檢查"),
        narrative_summary=body, situation_class="工作",
    )
    assert store.insert_episode(ep)
    store.insert_episode_review(f"rev_{ep_id}", ep_id, "approved", note="ok", reviewer="owner")


def main() -> None:
    store = Store(":memory:")
    try:
        rows_spec = [
            ("ep_today_routine", 0.0, "note", "今日發布檢查清單", "今天部署服務時使用的發布檢查清單與健康確認步驟。", ("work",)),
            ("ep_90d_routine", 90.0, "note", "九十天前發布檢查清單", "九十天前部署服務時使用的發布檢查清單與例行紀錄。", ("work",)),
            ("ep_1000d_routine", 1000.0, "note", "千日前發布檢查清單", "千日前部署服務時使用的發布檢查清單與歷史備註。", ("work",)),
            ("ep_90d_protected", 90.0, "owner_profile", "核心發布保護原則（Protected）", "發布檢查清單必須先通過測試與零PII掃描才允許上線。", ("work", "protected")),
        ]
        for ep_id, age, kind, title, body, tags in rows_spec:
            _insert(store, ep_id=ep_id, days_ago=age, kind=kind, title=title, body=body, tags=tags)

        # Feed equal FTS scores so ranking differences reflect decay + protection cleanly.
        fts_equal = [(ep_id, 1.0) for ep_id, *_ in rows_spec]
        hits = hybrid_recall(store, "發布檢查清單 deploy checklist", chat="workspace", limit=4, fts_hits=fts_equal, now=NOW)
        meta = {ep_id: (age, "protected" in tags or kind == "owner_profile") for ep_id, age, kind, _, _, tags in rows_spec}

        print(f"{'Rank':<5} {'Episode ID':<20} {'Age(d)':>7} {'Protected':>9} {'Decay':>8} {'Fused':>10}")
        print("-" * 65)
        weights: dict[str, float] = {}
        for rank, ev in enumerate(hits, 1):
            w = read_time_decay({"ts": ev.ts, "kind": ev.kind, "tags": ",".join(ev.tags)}, now=NOW)
            weights[ev.episode_id] = w
            age, prot = meta[ev.episode_id]
            print(f"{rank:<5} {ev.episode_id:<20} {age:>7.0f} {str(prot):>9} {w:>8.4f} {ev.fused:>10.6f}")

        assert weights["ep_90d_protected"] == 1.0
        assert weights["ep_today_routine"] == 1.0
        assert 0.35 <= weights["ep_1000d_routine"] < 0.36
        assert hits.index(next(h for h in hits if h.episode_id == "ep_90d_protected")) < hits.index(
            next(h for h in hits if h.episode_id == "ep_90d_routine")
        )
        print("Verified: protected=1.0000, ancient routine bounded by floor=0.3500.")
    finally:
        store.close()


if __name__ == "__main__":
    main()
