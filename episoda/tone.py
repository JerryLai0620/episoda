"""Deterministic delivery constraints derived from mood and message cues."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from .emotion import detect_mood

_MOOD_STYLES: dict[str, dict[str, str]] = {
    "嬲": dict(tone="firm", energy="high", warmth="cool", directness="direct",
               length="short", pace="quick"),
    "低落": dict(tone="soft", energy="low", warmth="warm", directness="soft",
                 length="short", pace="slow"),
    "擔心": dict(tone="reassuring", energy="normal", warmth="warm", directness="normal",
                 length="short", pace="normal"),
    "開心": dict(tone="warm", energy="high", warmth="warm", directness="normal",
                 length="short", pace="quick"),
    "攰": dict(tone="soft", energy="low", warmth="warm", directness="soft",
               length="short", pace="slow"),
    "迷惘": dict(tone="clear", energy="normal", warmth="neutral", directness="direct",
                 length="short", pace="slow"),
    "防備": dict(tone="direct", energy="normal", warmth="cool", directness="direct",
                 length="short", pace="normal"),
    "心軟": dict(tone="gentle", energy="normal", warmth="warm", directness="soft",
                 length="short", pace="slow"),
    "精神": dict(tone="warm", energy="high", warmth="warm", directness="normal",
                 length="short", pace="quick"),
    "平靜": dict(tone="neutral", energy="normal", warmth="neutral", directness="normal",
                 length="short", pace="normal"),
}

_LOW_ENERGY = ("攰", "累", "冇力", "想瞓", "眼瞓", "唉", "算啦", "是但", "隨便")
_COOL = ("唔使", "隨便你", "你鍾意", "哦", "是但")
_WARM = ("多謝", "鍾意", "想你", "陪我", "抱", "乖", "辛苦你")
_PLAYFUL = ("哈哈", "笑死", "抵死", "玩", "搞笑", "^^")
_SENSITIVE = ("自殺", "suicide", "kill myself", "唔想活", "想死", "去死", "死咗", "死掉")


@dataclass(frozen=True)
class Delivery:
    """Concrete phrasing constraints for the next turn."""

    tone: str = "neutral"
    mood: str = "平靜"
    energy: str = "normal"
    warmth: str = "neutral"
    directness: str = "normal"
    length: str = "short"
    pace: str = "normal"
    reason: str = ""

    def as_dict(self) -> dict[str, str]:
        return asdict(self)

    def directive(self) -> str:
        rules: list[str] = []
        rules.append({
            "firm": "用短句；先講界線或結論，唔好先鋪陳；唔好加 emoji；少用『可能』。",
            "soft": "句子放慢、放軟；先接住對方感受，再講事實；唔好急住給建議。",
            "reassuring": "先安撫，再給一個可做的下一步；唔好長篇分析。",
            "warm": "可以接住對方情緒，容許一點笑位；唔好變成客服式安慰。",
            "clear": "一次只講一個重點或一個問題；用具體例子，唔好抽象。",
            "direct": "直接講重點，唔好繞圈；保持禮貌但唔好過度熱情。",
            "urgent": "先講最急嘅一句；省略客套；一條訊息只做一件事。",
            "gentle": "語氣放輕；先確認對方想唔想講，唔好逼。",
            "playful": "可以玩一下、接住個玩笑；但唔好沖淡真正要講嘅事。",
            "neutral": "正常長度；唔好每段都用同一個開頭。",
        }[self.tone])
        rules.append({
            "high": "節奏快，句子短；一條訊息最多一個感嘆號。",
            "low": "句子短而慢；唔好開新話題；唔好逼對方決定。",
            "normal": "節奏自然，唔好趕。",
        }[self.energy])
        rules.append({
            "warm": "可以用近嘅稱呼，可以講自己感受；唔好突然文縐縐。",
            "cool": "保持距離；用事實和邊界，唔好撒嬌。",
            "neutral": "保持自然，唔好突然太熱情。",
        }[self.warmth])
        if self.directness == "direct":
            rules.append("唔好用『其實』『可能』『係咁嘅』開頭。")
        elif self.directness == "soft":
            rules.append("可以用『我覺得』『我擔心』開頭。")
        rules.append({
            "one_line": "目標 1–2 句，唔好列點，唔好加總結。",
            "short": "目標 2–5 句，唔好長篇。",
            "paragraph": "可以一段，但唔好超過 6 句。",
        }[self.length])
        rules.append("唔好用固定開場（『明白』『收到』『好呀』）或固定結尾（『有需要再講』）。")
        return "\n".join("- " + rule for rule in rules)

    def compact_hint(self) -> str:
        len_hint = {
            "one_line": "1–2 句短答",
            "short": "2–4 句短答",
            "paragraph": "簡短一段內答完",
        }.get(self.length, "短答")
        tone_hint = {
            "firm": "直講重點",
            "soft": "語氣放輕接住感受",
            "reassuring": "先安撫再講下一步",
            "warm": "輕鬆有笑位",
            "clear": "一次講一個重點",
            "direct": "直接講重點",
            "urgent": "先講最急嗰句",
            "gentle": "輕聲確認",
            "playful": "接住玩笑自然傾",
            "neutral": "自然口語",
        }.get(self.tone, "自然口語")
        return f"心情{self.mood}｜{tone_hint}，{len_hint}，保持地道口語、少用書面語或列點。"[:120]


def delivery_for(
    text: str,
    mood: str = "",
    *,
    is_group: bool = False,
    addressed: bool = True,
    intent: str = "statement",
    urgency: str = "low",
    safety: str = "normal",
) -> Delivery:
    """Choose delivery constraints from mood and message surface cues."""
    lowered = (text or "").lower()
    detected = mood or detect_mood(text)
    base = _MOOD_STYLES.get(detected, _MOOD_STYLES["平靜"])
    out = Delivery(mood=detected, **base)

    if safety in ("sensitive", "injection") or any(w in lowered for w in _SENSITIVE):
        out = replace(
            out, tone="gentle", energy="normal", warmth="warm",
            directness="soft", length="short", pace="slow", reason="sensitive",
        )
    if urgency == "high":
        out = replace(
            out, tone="urgent", energy="high", pace="quick",
            length="one_line", reason="urgent",
        )

    if intent == "question" and detected == "平靜":
        out = replace(
            out, tone="clear", directness="direct", length="short", reason="question",
        )

    if out.reason not in ("sensitive", "urgent"):
        if any(w in lowered for w in _LOW_ENERGY):
            out = replace(out, energy="low", pace="slow")
        if any(w in lowered for w in _COOL):
            out = replace(out, warmth="cool")
        elif any(w in lowered for w in _WARM):
            out = replace(out, warmth="warm")
        if any(w in lowered for w in _PLAYFUL) and out.tone in ("neutral", "warm", "clear"):
            out = replace(out, tone="playful")

    if is_group and addressed:
        out = replace(
            out,
            length="one_line" if out.length == "short" else out.length,
            reason=out.reason or "group",
        )

    return out
