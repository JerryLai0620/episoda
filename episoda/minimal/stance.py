from __future__ import annotations

from ..emotion import detect_mood
from .contracts import Evidence, StanceLine


def _word(value: float, low: float, high: float, low_word: str, mid_word: str, high_word: str) -> str:
    if value <= low:
        return low_word
    if value >= high:
        return high_word
    return mid_word


def _safety(meters: dict) -> float:
    value = meters.get("safety")
    if value is None and meters.get("defensiveness") is not None:
        return 1.0 - float(meters["defensiveness"])
    return 0.5 if value is None else float(value)


def distill(meters: dict | None, evidence: list[Evidence], text: str = "") -> StanceLine:
    if not meters or meters.get("source") in (None, "", "unobserved"):
        line = "當下狀態未觀察到。"
        if evidence:
            line += "有可取回的經歷。"
        return StanceLine(line, "未觀察到")

    closeness = float(meters.get("closeness", 0.0))
    safety = _safety(meters)
    confusion = float(meters.get("confusion", 0.0))
    energy = float(meters.get("energy", 0.5))

    parts = [
        _word(closeness, -0.3, 0.3, "遠", "中距", "近"),
        _word(safety, 0.35, 0.7, "有防備", "中等安心", "安心"),
        _word(energy, 0.3, 0.6, "能量低", "能量中等", "能量高"),
    ]
    tail = "困惑高。" if confusion >= 0.6 else "困惑低。"
    if not evidence:
        tail += "無相關經歷。"
    mood = detect_mood(
        text,
        situation=evidence[0].situation_class if evidence else "",
        energy=energy,
        safety=safety,
        confusion=confusion,
    )
    return StanceLine("心情：" + mood + "。" + "，".join(parts) + "。" + tail, mood)
