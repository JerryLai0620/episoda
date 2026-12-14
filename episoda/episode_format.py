"""Canonical four-part Episode body format and write-time format gate.

Every episodic memory (conversation, live, curated, reflection) is structured as:

    【內容】        what happened, without interpretation
    【Thread】      the conversational/logical thread it belongs to
    【我理解的意思】 what the agent understands it to mean
    【我的回應】    what the agent did, said, or decided in response
"""
from __future__ import annotations

import re
from typing import Mapping

SECTIONS: tuple[tuple[str, str], ...] = (
    ("content", "【內容】"),
    ("thread", "【Thread】"),
    ("understanding", "【我理解的意思】"),
    ("response", "【我的回應】"),
)
HEADERS: tuple[str, ...] = tuple(header for _, header in SECTIONS)

TRANSCRIPT_LINE = re.compile(r"^\[\d{4}-\d{2}-\d{2}T[^\]]*\]\s+(in|out)\b")
DOCUMENT_KINDS = frozenset({"soul", "owner_profile", "policy", "decision"})
STRICT_KINDS = frozenset({"conversation", "live", "curated", "reflection"})

CANTONESE_MARKERS = "咗嘅喺佢哋冇睇嗰啲嚟攞嘢唔咁噉啦囉嘛咩"
_CANTONESE = re.compile(f"[{CANTONESE_MARKERS}]")


def render_body(*, content: str, thread: str, understanding: str, response: str) -> str:
    """Render an Episode body in canonical four-part order."""
    values = {
        "content": content,
        "thread": thread,
        "understanding": understanding,
        "response": response,
    }
    parts: list[str] = []
    for key, header in SECTIONS:
        value = str(values[key] or "").strip()
        if not value:
            raise ValueError(f"episode section is empty: {header}")
        parts.append(f"{header}\n{value}")
    return "\n\n".join(parts)


def section_indexes(body: str) -> list[int]:
    """Return the start offset of each canonical header, or -1 when absent."""
    text = str(body or "")
    return [text.find(header) for header in HEADERS]


def missing_sections(body: str) -> list[str]:
    """Return headers that are absent or out of canonical order."""
    indexes = section_indexes(body)
    missing: list[str] = []
    previous = -1
    for header, index in zip(HEADERS, indexes):
        if index < 0 or index < previous:
            missing.append(header)
            continue
        previous = index
    return missing


def is_structured(body: str) -> bool:
    """True when the body has all four non-empty sections in canonical order."""
    text = str(body or "")
    indexes = section_indexes(text)
    if any(index < 0 for index in indexes):
        return False
    if indexes != sorted(indexes):
        return False
    bounds = indexes + [len(text)]
    for position, header in enumerate(HEADERS):
        start = indexes[position] + len(header)
        end = bounds[position + 1]
        if not text[start:end].strip():
            return False
    return True


def assert_structured(body: str) -> str:
    """Validate a body and return it unchanged; raise ValueError otherwise."""
    if not is_structured(body):
        missing = ", ".join(missing_sections(body)) or "non-empty sections"
        raise ValueError(f"episode body is not in the four-part format: {missing}")
    return body


def is_written_chinese(text: object) -> bool:
    """True when ``text`` contains no Cantonese-only particle."""
    return not _CANTONESE.search(str(text or ""))


def sections_ok(sections: Mapping[str, str]) -> bool:
    """True when a model draft satisfies written-Chinese four-section constraints."""
    body_text = "\n".join(str(value or "") for value in sections.values())
    if not is_written_chinese(body_text):
        return False
    if any(header in body_text for header in HEADERS):
        return False
    if body_text.count("「") != body_text.count("」"):
        return False
    response = str(sections.get("response") or "").strip()
    if not response.endswith(("？", "?")):
        return False
    return response.count("？") + response.count("?") == 1


class EpisodeFormatError(ValueError):
    """Raised when an Episode would be written without the canonical shape."""


def looks_like_transcript(body: str) -> bool:
    lines = [line for line in str(body or "").splitlines() if line.strip()]
    hits = sum(1 for line in lines if TRANSCRIPT_LINE.match(line))
    return hits >= 2 or (hits == 1 and len(lines) <= 3)


def check_episode(
    *,
    body: str,
    kind: str,
    narrative_summary: str = "",
    subjective_thought: str = "",
) -> list[str]:
    """Return validation problems for an Episode. Empty list means valid."""
    kind = str(kind or "").strip().lower()
    if kind in DOCUMENT_KINDS:
        return []
    problems: list[str] = []
    if looks_like_transcript(body):
        problems.append(
            "body is a raw message transcript; summarise it into the four-part "
            "format instead of storing the conversation"
        )
    if kind in STRICT_KINDS:
        missing = missing_sections(body)
        if missing:
            problems.append("missing or out-of-order sections: " + "、".join(missing))
        if not str(narrative_summary or "").strip():
            problems.append("narrative_summary is empty (what happened?)")
        if not str(subjective_thought or "").strip():
            problems.append("subjective_thought is empty (how did it feel?)")
    return problems


def require_episode(
    *,
    body: str,
    kind: str,
    narrative_summary: str = "",
    subjective_thought: str = "",
) -> None:
    problems = check_episode(
        body=body,
        kind=kind,
        narrative_summary=narrative_summary,
        subjective_thought=subjective_thought,
    )
    if problems:
        raise EpisodeFormatError("; ".join(problems))
