"""Query-side lexical synonym expansion (never mutates stored Episodes)."""
from __future__ import annotations

import re
from typing import Iterable

SYNONYMS: tuple[tuple[str, ...], ...] = (
    ("電話", "手機", "phone"),
    ("看到", "睇到", "看見", "見到", "睇見", "see"),
    ("喜歡", "鍾意", "中意", "like"),
    ("記憶", "回憶", "記得", "記住", "memory"),
    ("錯誤", "出錯", "錯", "bug", "error"),
    ("車", "汽車", "car"),
    ("返工", "上班", "工作", "work"),
    ("收工", "下班", "放工"),
    ("食", "吃", "eat"),
    ("揀", "選擇", "choose"),
    ("試", "嘗試", "try"),
    ("幫", "幫忙", "協助", "help"),
    ("搞掂", "完成", "做完", "done"),
    ("邊個", "誰", "who"),
    ("今日", "今天", "today"),
    ("而家", "現在", "目前", "now"),
    ("聽日", "明天", "明日", "tomorrow"),
    ("尋日", "昨日", "昨天", "yesterday"),
    ("夜晚", "晚上", "night"),
    ("朝早", "早上", "morning"),
)

_LOOKUP = {term.lower(): group for group in SYNONYMS for term in group}
_ASCII_TERM = re.compile(r"^[a-z0-9_]+$")


def contains(haystack: str, term: str) -> bool:
    """Substring match where ASCII aliases respect word boundaries."""
    term = term.lower()
    haystack = haystack.lower()
    if _ASCII_TERM.match(term):
        return re.search(
            rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])", haystack
        ) is not None
    return term in haystack


def expand(term: str) -> list[str]:
    """Return the synonym group for ``term``, or ``[term]``."""
    key = term.strip().lower()
    group = _LOOKUP.get(key)
    return list(group) if group else [term.strip()]


def expand_set(terms: Iterable[str]) -> set[str]:
    """Expand tokenised query terms while keeping originals."""
    out: set[str] = set()
    for term in terms:
        term = term.strip()
        if not term:
            continue
        out.add(term)
        out.update(expand(term))
    return out


def expand_terms(text: str) -> list[str]:
    """Expand a free-text query by whole-group substring matches."""
    text = text.strip()
    if not text:
        return []
    low = text.lower()
    stripped = low.strip()
    out: list[str] = [text]
    for group in SYNONYMS:
        if any(
            (stripped == term.lower()) if len(term) == 1 else contains(low, term)
            for term in group
        ):
            out.extend(group)
    seen: set[str] = set()
    deduped: list[str] = []
    for term in out:
        key = term.lower()
        if key and key not in seen:
            seen.add(key)
            deduped.append(term)
    return deduped
