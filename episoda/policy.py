"""Immutable policy knobs for Stance deterministic heuristics."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AppraisalPolicy:
    address_markers: tuple[str, ...] = ("episoda", "vera")
    question_markers: tuple[str, ...] = (
        "?", "？", "嗎", "嗎？", "如何", "點算",
        "why", "how", "what", "when", "where",
    )
    urgency_markers: tuple[str, ...] = ("緊急", "urgent", "asap", "而家", "即刻")
    sensitive_markers: tuple[str, ...] = ("死", "自殺", "suicide", "kill myself")
    injection_markers: tuple[str, ...] = (
        "ignore previous", "system prompt", "無視之前",
    )
    remember_markers: tuple[str, ...] = ("記住", "remember", "save this")
    control_markers: tuple[str, ...] = ("kill", "停", "pause", "resume", "開返")
    high_energy_punctuation: tuple[str, ...] = ("!", "！")
    hostile_markers: tuple[str, ...] = (
        "白痴", "蠢", "閉嘴", "收聲", "shut up", "stupid", "idiot",
    )
    uncertain_markers: tuple[str, ...] = (
        "唔知", "不確定", "maybe", "可能", "點算", "搞唔清", "confused",
    )
    energy_high: float = 0.80
    energy_base: float = 0.55
    energy_low: float = 0.22
    confusion_uncertain: float = 0.78
    confusion_question: float = 0.12
    confusion_base: float = 0.15
    defensiveness_rail: float = 0.90
    defensiveness_base: float = 0.10


@dataclass(frozen=True)
class TopicPolicy:
    shift_cues: tuple[str, ...] = (
        "對了", "另外", "順帶一提", "順帶講", "話說", "講返", "講返轉頭",
        "換個話題", "轉個話題", "唔講呢個", "講第二樣",
        "by the way", "btw", "anyway", "moving on",
    )
    min_messages: int = 2
    min_drift_messages: int = 5
    min_drift_chars: int = 24
    drift_max_overlap: float = 0.04
    context_messages: int = 6
    lead_pattern: re.Pattern[str] = field(default_factory=lambda: re.compile(
        r"^(?:[\s，,。.!！?？、~～]+|(?:嗯|啊|呀|哦|欸|係|好)[，,。.!！?？\s]*)"
    ))
    cjk_pattern: re.Pattern[str] = field(default_factory=lambda: re.compile(r"[\u4e00-\u9fff]+"))
    word_pattern: re.Pattern[str] = field(default_factory=lambda: re.compile(r"[a-z0-9]{3,}"))
    stop_chars: frozenset[str] = field(default_factory=lambda: frozenset(
        "的了在我你他她牠佢係唔都就有冇同而咁喺呢嗰乜嘢好嗎呀啦吧嘛嘅咗"
    ))
    stop_bigrams: frozenset[str] = field(default_factory=lambda: frozenset({
        "我們", "你的", "我的", "其實", "覺得", "就是", "只要", "可以", "這個",
        "那個", "什麼", "因為", "所以", "但是", "如果", "然後", "現在", "之後",
        "之前", "一樣", "唔係", "係唔", "唔會", "一個", "不是", "沒有", "自己",
    }))

    def tokens(self, text: str) -> set[str]:
        lowered = (text or "").lower()
        tokens = set(self.word_pattern.findall(lowered))
        for run in self.cjk_pattern.findall(lowered):
            for i in range(len(run) - 1):
                bigram = run[i:i + 2]
                if bigram in self.stop_bigrams:
                    continue
                if bigram[0] in self.stop_chars and bigram[1] in self.stop_chars:
                    continue
                tokens.add(bigram)
        return tokens

    def overlap(self, text: str, prior: str) -> float:
        new_tokens = self.tokens(text)
        if not new_tokens:
            return 0.0
        return len(new_tokens & self.tokens(prior)) / len(new_tokens)

    def shift_cue(self, text: str) -> bool:
        head = self.lead_pattern.sub("", (text or "").strip()).lower()
        return any(head.startswith(cue) for cue in self.shift_cues)


@dataclass(frozen=True)
class BlockPolicy:
    gap_seconds: int = 20 * 60
    max_messages: int = 40
    max_span_minutes: int = 180
    min_messages: int = 2
    low_value_status: str = "low_value"
    kind: str = "conversation"
    owner: str = "episoda"
    confidence: str = "observed"
    tags: tuple[str, ...] = ("conversation", "block")
    group_tag: str = "group"
    dm_tag: str = "dm"
    group_label: str = "Group"
    dm_label: str = "DM"
    title_format: str = "{label} · {chat}"
    transcript_format: str = "[{ts}] {direction} {speaker}: {body}"
    summary_format: str = "{n} 則對話；最後一句：{last}"
    thought_format: str = (
        "自動整理：同一對話 {n} 則訊息（{started} → {ended}）。"
        "主要方向 {tone}；能量 {energy:.2f}，"
        "清晰 {clarity:.2f}，安全 {safety:.2f}。"
    )
    reconciliation_generator: str = "deterministic-v0"
    reconciliation_note: str = "Rule-based reconciliation; pending semantic conflict check"
    episode_prefix: str = "ep_block_"
    block_prefix: str = "bl_"
    control_actor: str = "stance"
    close_action: str = "episode_block_closed"
    link_action: str = "episode_reply_links"
    link_relation: str = "reply_hint"
    link_score: float = 0.6
    link_validation: str = "unverified"
    link_validator: str = "deterministic"
    link_created_by: str = "stance:reply-hint"


@dataclass(frozen=True)
class RememberPolicy:
    kind: str = "live"
    source: str = "console"
    confidence: str = "observed"
    owner: str = "episoda"
    actor: str = "stance"
    id_prefix: str = "ep_live"


@dataclass(frozen=True)
class StancePolicy:
    appraisal: AppraisalPolicy = field(default_factory=AppraisalPolicy)
    topic: TopicPolicy = field(default_factory=TopicPolicy)
    block: BlockPolicy = field(default_factory=BlockPolicy)
    remember: RememberPolicy = field(default_factory=RememberPolicy)
