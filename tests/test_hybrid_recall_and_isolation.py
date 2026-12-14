"""Unit tests for hybrid recall, RRF, governance weights, and chat isolation."""
from __future__ import annotations

from episoda.episode import Episode
from episoda.minimal.hybrid import hybrid_recall
from episoda.minimal.recall import recall
from episoda.store import Store
from episoda.vectors import center_corpus


def _ep(ep_id: str, *, title: str, body: str, chat: str = "", anchors: tuple[str, ...] = ()) -> Episode:
    return Episode(
        id=ep_id,
        kind="conversation",
        owner="episoda",
        ts="2026-12-10T10:00:00+00:00",
        source="test",
        confidence="high",
        title=title,
        body=body,
        tags=("test",),
        chat=chat,
        anchors=anchors,
        narrative_summary=body,
        situation_class="對話",
    )


def test_cross_chat_isolation_and_review_isolation() -> None:
    store = Store(":memory:")
    try:
        store.insert_episode(_ep("ep_dm", title="DM Secret", body="Chuck is planning a surprise birthday party for Vera.", chat="dm-chuck", anchors=("surprise", "birthday")))
        store.insert_episode(_ep("ep_grp", title="Group Talk", body="Vera ordered matcha cake in family group.", chat="family-group", anchors=("matcha", "cake")))
        store.insert_episode(_ep("ep_unrev", title="Draft Watch", body="Alex asked about Swatch watches.", chat="family-group"))
        store.insert_episode_review("r1", "ep_dm", "approved")
        store.insert_episode_review("r2", "ep_grp", "approved")
        store.insert_episode_review("r3", "ep_unrev", "needs_revision", note="unverified")

        group_hits = hybrid_recall(store, "surprise birthday party Vera", chat="family-group", limit=5)
        assert all(h.episode_id != "ep_dm" for h in group_hits)

        dm_hits = hybrid_recall(store, "surprise birthday party Vera", chat="dm-chuck", limit=5)
        assert [h.episode_id for h in dm_hits] == ["ep_dm"]

        # Unapproved needs_revision stays excluded unless include_unapproved=True
        default_hits = hybrid_recall(store, "Swatch watches Alex", chat="family-group")
        assert all(h.episode_id != "ep_unrev" for h in default_hits)
        opt_in_hits = hybrid_recall(store, "Swatch watches Alex", chat="family-group", include_unapproved=True)
        assert any(h.episode_id == "ep_unrev" and h.unapproved for h in opt_in_hits)
    finally:
        store.close()


def test_provisional_governance_penalty_and_hybrid_vectors() -> None:
    rows = [
        {
            "id": "ep_prov",
            "title": "Deploy Strategy",
            "body": "Deploy strategy uses blue-green rollout.",
            "situation_class": "工作",
            "tags": "work",
            "kind": "note",
            "review_decision": "provisional",
            "ts": "2026-12-14T00:00:00+00:00",
        },
        {
            "id": "ep_appr",
            "title": "Deploy Strategy",
            "body": "Deploy strategy uses blue-green rollout.",
            "situation_class": "工作",
            "tags": "work",
            "kind": "note",
            "review_decision": "approved",
            "ts": "2026-12-14T00:00:00+00:00",
        },
    ]
    centered, mean = center_corpus({
        "ep_prov": [1.0, 0.0],
        "ep_appr": [1.0, 0.0],
        "ep_other": [0.0, 1.0],
    })
    from episoda.vectors import center_query

    hits = recall(
        rows,
        "Deploy strategy blue-green",
        vectors=centered,
        query_vec=center_query([1.0, 0.0], mean),
        now="2026-12-14T00:00:00+00:00",
    )
    assert [h.episode_id for h in hits] == ["ep_appr", "ep_prov"]
    assert hits[0].fused > hits[1].fused
    assert hits[1].provisional is True
