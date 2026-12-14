from __future__ import annotations

from dataclasses import dataclass, field

from ..tone import Delivery


@dataclass(frozen=True)
class Evidence:
    """One recalled Episode plus any Claims linked to it."""

    episode_id: str
    title: str
    narrative: str
    situation_class: str
    claim_ids: tuple[str, ...] = field(default_factory=tuple)
    claim_texts: tuple[str, ...] = field(default_factory=tuple)
    tags: tuple[str, ...] = field(default_factory=tuple)
    score: float = 0.0
    matched: tuple[str, ...] = field(default_factory=tuple)
    fused: float = 0.0
    kind: str = ""
    unapproved: bool = False
    review_status: str = ""
    provisional: bool = False
    ts: str = ""


@dataclass(frozen=True)
class StanceLine:
    """Distilled stance: no raw floats, at most one short sentence."""

    text: str
    mood: str = ""


@dataclass(frozen=True)
class GateDecision:
    """Decide output. Legal actions are speak / silent / ask."""

    action: str
    tone_hint: str = "neutral"
    cited_evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    reason: str = ""
    situation_class: str = "unknown"
    topic_hits: tuple[str, ...] = field(default_factory=tuple)
    uncertainty: float = 1.0
    evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    delivery: Delivery | None = None

    def __post_init__(self) -> None:
        if self.action not in ("speak", "silent", "ask"):
            raise ValueError(f"invalid action: {self.action}")
