"""Deterministic speaker attribution verification for group transcripts."""
from __future__ import annotations

import re
from typing import Any, Iterable

_TRANSCRIPT_SPEAKER = re.compile(
    r"^\[\d{4}-\d{2}-\d{2}T[^\]]*\]\s+(?:in|out)\s+([^:\n]{1,60}?):", re.M,
)
_REQUEST_WORDS = re.compile(r"(問|請|要求|想|希望|推薦|叫|吩咐|話|講|答|講解|解釋|[?？])")


def transcript_speakers(
    transcript: str,
    *,
    assistant_names: Iterable[str] = ("episoda", "assistant"),
) -> list[str]:
    """Distinct human speakers in a block transcript in first-seen order."""
    ignored = {str(name).strip().lower() for name in assistant_names if str(name).strip()}
    names: list[str] = []
    for raw in _TRANSCRIPT_SPEAKER.findall(str(transcript or "")):
        name = " ".join(str(raw).split())
        if not name or name.lower() in ignored:
            continue
        if name not in names:
            names.append(name)
    return names


def speaker_tags(
    transcript: str,
    *,
    assistant_names: Iterable[str] = ("episoda", "assistant"),
) -> tuple[str, ...]:
    """One ``speaker:<slug>`` tag per human speaker in the transcript."""
    tags = []
    for name in transcript_speakers(transcript, assistant_names=assistant_names):
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if slug:
            tags.append("speaker:" + slug)
    return tuple(tags)


def _speaker_lines(transcript: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current = ""
    for line in str(transcript or "").splitlines():
        match = _TRANSCRIPT_SPEAKER.match(line)
        if match:
            current = " ".join(match.group(1).split())
            body = line[match.end():].strip()
            out.setdefault(current, []).append(body)
        elif current and line.strip():
            out[current].append(line.strip())
    return out


def attribution_problem(
    body: str,
    transcript: str,
    owner: str = "",
    *,
    assistant_names: Iterable[str] = ("episoda", "assistant"),
) -> str:
    """Catch omitted speakers or phantom attribution in multi-speaker summaries."""
    text = str(body or "")
    names = transcript_speakers(transcript, assistant_names=assistant_names)

    def _is_owner(name: str) -> bool:
        return bool(owner) and owner.lower() in name.lower()

    def _mentioned(name: str) -> bool:
        lowered = text.lower()
        if name.lower() in lowered:
            return True
        first = name.split()[0] if name.split() else ""
        return len(first) >= 2 and first.lower() in lowered

    others = [name for name in names if not _is_owner(name)]
    if len(others) >= 2:
        missing = [name for name in others if not _mentioned(name)]
        if missing:
            return "多人對話（" + "、".join(others) + "）但內文未提到：" + "、".join(missing)
    if owner:
        owner_present = any(_is_owner(name) for name in names)
        if not owner_present:
            pattern = re.compile(
                re.escape(owner) + r"[^。；\n]{0,24}(說|講|問|答|表示|要求|告知|抱怨|指出|話|請|推薦)"
            )
            hit = pattern.search(text)
            if hit:
                return f"{owner} 不在場，但內文寫 {owner}{hit.group(1)}…"
    return ""


def _tokens(text: str) -> set[str]:
    flat = str(text or "").lower()
    words = set(re.findall(r"[a-z0-9]{4,}", flat))
    grams = set()
    for run in re.findall(r"[\u4e00-\u9fff]+", flat):
        grams.update(run[i:i + 2] for i in range(len(run) - 1))
    return words | grams


def speaker_claims_problem(
    episode: dict[str, Any],
    transcript: str,
    *,
    assistant_names: Iterable[str] = ("episoda", "assistant"),
) -> str:
    """Verify drafted ``speakers:[{name, said}]`` against each speaker's lines."""
    names = transcript_speakers(transcript, assistant_names=assistant_names)
    if len(names) < 2:
        return ""
    declared = episode.get("speakers")
    if not isinstance(declared, list) or not declared:
        return "缺少 speakers 欄位（逐人發言歸屬）"
    entries = [item for item in declared if isinstance(item, dict)]
    lines_by_name = _speaker_lines(transcript)
    for name in names:
        match = next(
            (
                item
                for item in entries
                if str(item.get("name") or "").strip().lower() in name.lower()
                or name.lower() in str(item.get("name") or "").strip().lower()
            ),
            None,
        )
        if match is None:
            return "speakers 未列出：" + name
        said = str(match.get("said") or "").strip()
        if len(said) < 2:
            continue
        owner_lines = " ".join(lines_by_name.get(name, []))
        own = _tokens(said) & _tokens(owner_lines)
        if own:
            continue
        best_other = 0
        for other, other_lines in lines_by_name.items():
            if other == name:
                continue
            best_other = max(
                best_other,
                len(_tokens(said) & _tokens(" ".join(other_lines))),
            )
        if best_other >= 2:
            return f"{name} 的 said 更似另一位成員的發言：" + said[:40]
    return ""
