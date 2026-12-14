from __future__ import annotations

from dataclasses import dataclass, replace

from .contracts import Evidence, GateDecision, StanceLine
from .express import Model, express
from .gate import decide
from .recall import recall, recent_raw_evidence
from .stance import distill


@dataclass(frozen=True)
class LoopPlan:
    text: str
    evidence: list[Evidence]
    stance: StanceLine
    decision: GateDecision


@dataclass(frozen=True)
class LoopResult:
    text: str
    evidence: list[Evidence]
    stance: StanceLine
    decision: GateDecision
    output: str | None


class MinimalLoop:
    """Reference read-only recall -> stance -> gate -> express chain."""

    def __init__(self, store, model: Model | None = None):
        self.store = store
        self.model = model

    def plan(self, text: str, *, chat: str = "minimal") -> LoopPlan:
        evidence = recall(self.store.recall_candidates(chat=chat), text)
        if not evidence:
            evidence = recent_raw_evidence(self.store, chat)
        evidence = self._attach_claims(evidence)
        stance = distill(self.store.meters(), evidence, text)
        decision = decide(text, evidence, stance)
        return LoopPlan(text=text, evidence=evidence, stance=stance, decision=decision)

    def run(self, text: str, *, chat: str = "minimal") -> LoopResult:
        plan = self.plan(text, chat=chat)
        output = express(plan.decision, plan.stance, plan.evidence, model=self.model)
        return LoopResult(
            text=plan.text,
            evidence=plan.evidence,
            stance=plan.stance,
            decision=plan.decision,
            output=output,
        )

    def _attach_claims(self, evidence: list[Evidence]) -> list[Evidence]:
        rows = self.store.claims_for_episodes([e.episode_id for e in evidence])
        by_episode: dict[str, list[dict]] = {}
        for row in rows:
            by_episode.setdefault(str(row["episode_id"]), []).append(row)
        out: list[Evidence] = []
        for e in evidence:
            claims = by_episode.get(e.episode_id, [])
            out.append(
                replace(
                    e,
                    claim_ids=tuple(str(c["id"]) for c in claims),
                    claim_texts=tuple(str(c["text"]) for c in claims),
                )
            )
        return out
