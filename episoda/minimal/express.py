from __future__ import annotations

from collections.abc import Callable

from ..tone import delivery_for
from .contracts import Evidence, GateDecision, StanceLine

Model = Callable[[str], str]


def _gist(text: str, limit: int = 160) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def build_prompt(decision: GateDecision, stance: StanceLine, evidence: list[Evidence]) -> str:
    delivery = decision.delivery or delivery_for("", stance.mood or "平靜")
    lines = [
        "Only express the decided content without inventing unverified facts.",
        f"Decision: {decision.action}; tone: {decision.tone_hint}",
        f"Background stance: {stance.text}",
        f"Mood: {stance.mood or '平靜'}.",
        f"Delivery: tone={delivery.tone}, mood={delivery.mood}, energy={delivery.energy}, "
        f"warmth={delivery.warmth}, length={delivery.length}.",
        delivery.directive(),
        "Recalled Episodes (use episoda.Store.get_episode for full text if needed):",
    ]
    for e in evidence:
        tags = ",".join(e.tags[:8]) or "-"
        lines.append(f"- [{e.episode_id}] {e.title} | tags: {tags} | {_gist(e.narrative)}")
        for claim in e.claim_texts:
            lines.append(f"  - claim: {_gist(claim, 120)}")
    return "\n".join(lines)


def express(
    decision: GateDecision,
    stance: StanceLine,
    evidence: list[Evidence],
    *,
    model: Model | None = None,
) -> str | None:
    if decision.action == "silent":
        return None
    if model is None:
        raise RuntimeError("express requires a model for speak/ask")
    return model(build_prompt(decision, stance, evidence)).strip() or None
