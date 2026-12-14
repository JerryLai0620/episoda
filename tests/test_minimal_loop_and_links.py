"""Unit tests for MinimalLoop, Writer, linker, vectors, and synonyms."""
from __future__ import annotations

from episoda.episode import Episode
from episoda.links import build_links, expand, suggest_links
from episoda.minimal import MinimalLoop
from episoda.minimal.writer import Writer
from episoda.store import Store
from episoda.synonyms import expand_terms
from episoda.vectors import center_corpus, center_query, pack_vector, unpack_vector


def test_minimal_loop_and_writer() -> None:
    store = Store(":memory:")
    try:
        store.set_meters(closeness=0.8, safety=0.9, confusion=0.1, energy=0.6)
        writer = Writer(store)
        ep = writer.write_episode(
            episode_id="ep_m1",
            title="Coffee preference",
            body="Owner prefers pour-over Ethiopian coffee.",
            situation_class="偏好",
            chat="dm",
            claim_texts=("Prefers pour-over Ethiopian coffee",),
        )
        store.insert_episode_review("r_m1", ep.id, "approved")
        loop = MinimalLoop(store, model=lambda prompt: "Noted: pour-over Ethiopian coffee.")
        res = loop.run("我偏好咩咖啡？", chat="dm")
        assert res.decision.action in ("speak", "ask")
        assert res.output == "Noted: pour-over Ethiopian coffee."
        assert res.evidence[0].claim_texts == ("Prefers pour-over Ethiopian coffee",)
    finally:
        store.close()


def test_links_vectors_and_synonyms() -> None:
    assert "手機" in expand_terms("我的電話")
    packed = pack_vector([1.0, 2.0, -3.5])
    assert [round(v, 4) for v in unpack_vector(packed)] == [1.0, 2.0, -3.5]
    centered, mean = center_corpus({"a": [1.0, 0.0], "b": [0.0, 1.0]})
    assert len(centered) == 2 and len(mean) == 2
    assert len(center_query([1.0, 0.0], mean)) == 2

    store = Store(":memory:")
    try:
        e1 = Episode(
            id="ep_1", kind="note", owner="owner", ts="2026-12-01T10:00:00Z",
            source="test", confidence="high", title="ComfyUI RTX 4090 setup",
            body="Configured ComfyUI on RTX 4090.", tags=("gpu", "render"),
        )
        e2 = Episode(
            id="ep_2", kind="note", owner="owner", ts="2026-12-02T10:00:00Z",
            source="test", confidence="high", title="ComfyUI RTX 4090 workflow",
            body="Updated ComfyUI RTX 4090 nodes.", tags=("gpu", "render"),
        )
        store.insert_episode(e1)
        store.insert_episode(e2)
        store.insert_episode_review("r1", "ep_1", "approved")
        store.insert_episode_review("r2", "ep_2", "approved")
        report = build_links(store)
        assert report["inserted"] >= 1
        expanded = expand(store, ["ep_2"], hops=1, max_extra=3, min_score=0.5)
        assert any(item["episode_id"] == "ep_1" for item in expanded)
        assert suggest_links(e2.as_row(), [e1.as_row()])
    finally:
        store.close()
