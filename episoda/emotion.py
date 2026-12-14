"""Deterministic mood label cues for stance distillation."""
from __future__ import annotations

_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("嬲", (
        "嬲", "激氣", "火滾", "燥底", "離譜", "過份", "過分",
        "唔公平", "頂唔順", "唔滿意", "有冇搞錯", "咁都得",
        "忍唔住", "火都嚟", "angry", "furious", "annoyed",
    )),
    ("低落", (
        "唔開心", "傷心", "難過", "低落", "灰", "崩潰", "想喊",
        "喊咗", "心酸", "委屈", "失望", "心淡", "洩氣", "冇心機",
        "難受", "sad", "upset", "depressed",
    )),
    ("擔心", (
        "驚", "緊張", "擔心", "焦慮", "唔知點算", "好亂", "慌",
        "anxious", "nervous", "worried",
    )),
    ("開心", (
        "開心", "好正", "興奮", "期待", "多謝", "笑", "哈哈",
        "搞掂", "成功", "上線", "好消息", "鍾意", "正呀",
        "happy", "excited", "glad",
    )),
    ("攰", (
        "攰", "累", "眼瞓", "冇力", "想瞓", "散晒", "散咗", "殘晒",
        "虛脫", "冇晒力", "提唔起勁", "tired", "exhausted",
    )),
)


def detect_mood(
    text: str,
    *,
    situation: str = "",
    energy: float | None = None,
    safety: float | None = None,
    confusion: float | None = None,
) -> str:
    """Return one short mood label from explicit cues or runtime meters."""
    lowered = (text or "").lower()
    for mood, markers in _MARKERS:
        if any(marker in lowered for marker in markers):
            return mood

    situation = situation or ""
    if "炫耀" in situation or "好消息" in situation:
        return "開心"
    if "抱怨" in situation:
        return "低落"
    if "撒嬌" in situation:
        return "心軟"
    if confusion is not None and confusion >= 0.65:
        return "迷惘"
    if safety is not None and safety < 0.35:
        return "防備"
    if energy is not None and energy >= 0.70:
        return "精神"
    if energy is not None and energy <= 0.30:
        return "攰"
    return "平靜"
