from __future__ import annotations

from dataclasses import replace

from ..tone import delivery_for
from .contracts import Evidence, GateDecision, StanceLine
from .recall import situation_of, topics


def _make(
    action: str,
    tone: str,
    evidence: list[Evidence],
    text: str,
    cited: tuple[str, ...],
    reason: str,
    stance: StanceLine,
) -> GateDecision:
    top = evidence[0] if evidence else None
    matched = set(top.matched) if top else set()
    question = text.strip().endswith(("?", "？")) or any(h in text for h in ("點解", "如何", "點樣"))
    delivery = delivery_for(
        text,
        stance.mood,
        intent="question" if question else "statement",
        urgency="high" if tone == "urgent" else "low",
    )
    if delivery.tone == "neutral" and tone not in ("neutral",):
        delivery = replace(delivery, tone=tone)
    return GateDecision(
        action,
        delivery.tone,
        cited,
        reason,
        situation_class=situation_of(text),
        topic_hits=tuple(sorted(t for t in topics(text) if t in matched)),
        uncertainty=round(max(0.0, 1.0 - (top.score if top else 0.0)), 3),
        evidence_ids=tuple(e.episode_id for e in evidence),
        delivery=delivery,
    )


def decide(
    text: str,
    evidence: list[Evidence],
    stance: StanceLine,
    *,
    outcome_stats: dict | None = None,
) -> GateDecision:
    """Stateless speech gate: speak, stay silent, or ask."""
    if not evidence:
        return _make("silent", "neutral", evidence, text, (), "no relevant episode", stance)

    top = evidence[0]
    if top.situation_class == "收線" and top.score < 0.85:
        return _make(
            "silent",
            "neutral",
            evidence,
            text,
            (top.episode_id,),
            "closing episode with no strong reason to extend",
            stance,
        )

    if text.strip().endswith(("?", "？")) or any(h in text for h in ("點解", "如何", "點樣")):
        return _make("ask", "clear", evidence, text, (top.episode_id,), "question with evidence", stance)

    if top.score >= 0.55:
        return _make("speak", "direct", evidence, text, (top.episode_id,), "situation match", stance)
    return _make("ask", "gentle", evidence, text, (top.episode_id,), "weak match", stance)
