from __future__ import annotations

from ..config import iso, now
from ..episode import Episode
from ..situations import coerce_situation_class


class Writer:
    """Minimal-loop helper for writing Episodes and linked Claims."""

    def __init__(self, store):
        self.store = store

    def write_episode(
        self,
        *,
        episode_id: str,
        title: str,
        body: str,
        situation_class: str = "",
        chat: str = "minimal",
        ts: str | None = None,
        narrative_summary: str | None = None,
        claim_texts: tuple[str, ...] = (),
    ) -> Episode:
        stamp = ts or iso(now())
        if situation_class:
            situation_class = coerce_situation_class(situation_class)
        ep = Episode(
            id=episode_id,
            kind="conversation",
            owner="episoda",
            ts=stamp,
            source="writer",
            confidence="observed",
            title=title,
            body=body,
            tags=("conversation", situation_class) if situation_class else ("conversation",),
            chat=chat,
            situation_class=situation_class,
            narrative_summary=narrative_summary or body,
        )
        self.store.insert_episode(ep)
        for i, text in enumerate(claim_texts, 1):
            claim_id = f"{episode_id}-c{i}"
            self.store.insert_claim(claim_id, text, situation_class=situation_class)
            self.store.link_claim(episode_id, claim_id)
        return ep

    def write_claim(
        self, *, claim_id: str, text: str, episode_id: str, situation_class: str = ""
    ) -> bool:
        ok = self.store.insert_claim(claim_id, text, situation_class=situation_class)
        if ok:
            self.store.link_claim(episode_id, claim_id)
        return ok
