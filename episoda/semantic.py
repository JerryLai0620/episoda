"""Fail-closed semantic analysis interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from .policy import AppraisalPolicy, TopicPolicy

ANALYSIS_INTENTS = frozenset({"question", "statement", "request", "reflection"})
ANALYSIS_URGENCIES = frozenset({"low", "normal", "high"})
ANALYSIS_SAFETIES = frozenset({"normal", "sensitive", "injection"})


@dataclass(frozen=True)
class Analysis:
    intent: str | None = None
    urgency: str | None = None
    safety: str | None = None
    topic_shift: bool | None = None
    same_episode: bool | None = None
    confidence: float = 0.0
    reason: str = ""


class SemanticAnalyzer(ABC):
    """Interface Stance uses for optional semantic analysis."""

    @abstractmethod
    def analyze(self, text: str, recent_context: list[str]) -> Analysis:
        raise NotImplementedError


class NullAnalyzer(SemanticAnalyzer):
    """Explicit no-op analyzer when model analysis is disabled."""

    def analyze(self, text: str, recent_context: list[str]) -> Analysis:
        return Analysis(reason="null-analyzer")


class RuleBasedAnalyzer(SemanticAnalyzer):
    """Deterministic stand-in analyzer for offline testing."""

    def __init__(
        self,
        appraisal: AppraisalPolicy | None = None,
        topic: TopicPolicy | None = None,
    ):
        self.appraisal = appraisal or AppraisalPolicy()
        self.topic = topic or TopicPolicy()

    def analyze(self, text: str, recent_context: list[str]) -> Analysis:
        clean = (text or "").strip()
        lowered = clean.lower()
        if any(word in lowered for word in self.appraisal.sensitive_markers):
            safety = "sensitive"
        elif any(word in lowered for word in self.appraisal.injection_markers):
            safety = "injection"
        else:
            safety = "normal"
        question = any(mark in lowered for mark in self.appraisal.question_markers) or clean.endswith("?")
        if any(word in lowered for word in self.appraisal.urgency_markers):
            urgency = "high"
        elif question:
            urgency = "normal"
        else:
            urgency = "low"
        intent = "question" if question else "statement"

        topic_shift: bool | None = None
        same_episode: bool | None = None
        if recent_context:
            prior = " ".join(recent_context)
            if self.topic.shift_cue(clean):
                topic_shift = True
            elif len(clean) >= self.topic.min_drift_chars:
                topic_shift = self.topic.overlap(clean, prior) <= self.topic.drift_max_overlap
            else:
                topic_shift = False
            same_episode = not topic_shift
        return Analysis(
            intent=intent,
            urgency=urgency,
            safety=safety,
            topic_shift=topic_shift,
            same_episode=same_episode,
            confidence=0.5,
            reason="rule-based",
        )


def sanitize_analysis(value: object) -> Analysis:
    """Discard fields outside the advertised Analysis contract."""
    if not isinstance(value, Analysis):
        return Analysis(reason="invalid-analyzer-output")
    intent = value.intent if value.intent in ANALYSIS_INTENTS else None
    urgency = value.urgency if value.urgency in ANALYSIS_URGENCIES else None
    safety = value.safety if value.safety in ANALYSIS_SAFETIES else None
    topic_shift = value.topic_shift if isinstance(value.topic_shift, bool) else None
    same_episode = value.same_episode if isinstance(value.same_episode, bool) else None
    confidence = value.confidence
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        confidence = 0.0
    else:
        confidence = max(0.0, min(1.0, float(confidence)))
    reason = value.reason if isinstance(value.reason, str) else ""
    return Analysis(
        intent=intent,
        urgency=urgency,
        safety=safety,
        topic_shift=topic_shift,
        same_episode=same_episode,
        confidence=confidence,
        reason=reason,
    )
