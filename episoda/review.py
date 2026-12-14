"""Deterministic review cards for Episode drafts."""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

RISK_FLAGS: dict[str, str] = {
    "fragmented": "對話碎片化，缺少完整前後文",
    "multi_topic": "多個話題混在同一份 draft",
    "low_value": "低信息量，未必值得長期記住",
    "meme_only": "meme／貼圖主導，文字內容不足",
    "media_only": "只有媒體，冇足夠文字",
    "entity_error": "人物、角色或實體可能對錯",
    "pronoun_ambiguous": "代名詞或指代不明",
    "sarcasm_missed": "反諷／語氣可能判斷錯",
    "context_missing": "缺少理解所需上下文",
    "duplicate": "與現有記憶或另一份 draft 重複",
    "sensitive": "涉及敏感或私隱內容",
    "no_closure": "對話似乎未埋尾／未有結論",
    "low_text_density": "文字太少，信息密度低",
    "decision_flip": "Episode 含狀態翻轉／指令字眼，要人手確認 supersede",
    "unresolved_sender": "有 speaker 未能對應真實姓名",
    "overlap_draft": "與另一份 draft 共用訊息",
    "generation_error": "生成失敗或 provenance 不完整",
    "low_confidence": "模型自評信心低",
}

REVIEW_GATES: tuple[tuple[str, str], ...] = (
    ("boundary", "係咪單一、完整嘅話題？"),
    ("completeness", "呢段對話自己企唔企得住？需唔需要前文？"),
    ("attribution", "人物、主語、代名詞、誰對誰講，係咪正確？"),
    ("value", "將來仲會唔會值得記住？"),
    ("novelty", "同現有 Episode／其他 draft 有冇重複？"),
    ("safety", "有冇敏感、私隱或唔應該長期保存嘅內容？"),
)

HIGH_RISK_FLAGS = frozenset({
    "fragmented",
    "multi_topic",
    "low_value",
    "meme_only",
    "media_only",
    "entity_error",
    "pronoun_ambiguous",
    "sarcasm_missed",
    "duplicate",
    "sensitive",
    "overlap_draft",
    "unresolved_sender",
    "generation_error",
})

_MEDIA_BODY = re.compile(
    r"^\[(?:image|video|audio|voice|sticker|document|media|gif)\]$", re.IGNORECASE
)
_SENDER_PLACEHOLDER = re.compile(r"^U\d+$", re.IGNORECASE)


def normalize_risk_flags(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        code = str(item or "").strip().lower().replace(" ", "_")
        if code in RISK_FLAGS and code not in result:
            result.append(code)
    return result[:8]


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str:
    return str(value or "").strip()


def _is_media_body(body: str) -> bool:
    return bool(_MEDIA_BODY.match(body.strip()))


def _message_text(item: dict[str, Any]) -> str:
    body = _text(item.get("body"))
    return "" if _is_media_body(body) else body


def _excerpt(value: str, limit: int = 220) -> str:
    value = value.replace("\n", " ").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def _clock(ts: str) -> str:
    return ts[11:16] if len(ts) >= 16 else ts


def _build_checklist(draft: dict[str, Any], flags: list[str], overlap: list[str]) -> list[dict[str, str]]:
    payload = draft.get("payload") or {}
    ids = _as_list(draft.get("message_ids"))
    provenance = [
        item for item in _as_list(payload.get("provenance")) if isinstance(item, dict)
    ]
    provenance_ok = len(provenance) == len(ids) and bool(provenance)
    rows: list[dict[str, str]] = [
        {
            "key": "provenance",
            "question": "訊息 IDs 與 provenance 完整對得上？",
            "status": "pass" if provenance_ok else "fail",
        }
    ]
    for key, question in REVIEW_GATES:
        status = "human"
        if key == "novelty" and overlap:
            status = "review"
        if key == "attribution" and any(
            flag in flags for flag in ("entity_error", "pronoun_ambiguous", "unresolved_sender")
        ):
            status = "review"
        if key == "safety" and "sensitive" in flags:
            status = "review"
        rows.append({"key": key, "question": question, "status": status})
    return rows


def build_review_card(draft: dict[str, Any], *, brief: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build one non-authoritative review card from a draft."""
    payload = draft.get("payload") or {}
    provenance = [
        item for item in _as_list(payload.get("provenance")) if isinstance(item, dict)
    ]
    ids = _as_list(draft.get("message_ids"))
    review = draft.get("review") or {}

    text_bodies: list[str] = []
    media_count = 0
    image_context_count = 0
    names: list[str] = []
    for item in provenance:
        body = _text(item.get("body"))
        names.append(_text(item.get("sender_name") or item.get("sender_alias") or item.get("sender")))
        if item.get("image_context"):
            image_context_count += 1
        if _is_media_body(body) or item.get("media") or item.get("images") or item.get("kind") in {
            "media", "image", "video", "audio", "sticker", "document"
        }:
            media_count += 1
        text = _message_text(item)
        if text:
            text_bodies.append(text)

    text_chars = sum(len(body) for body in text_bodies)
    message_count = int(payload.get("message_count") or len(ids) or len(provenance) or 0)
    confidence = _text(payload.get("confidence")) or "draft"

    flags: list[str] = []
    flags.extend(normalize_risk_flags(payload.get("risk_flags")))

    def add(code: str) -> None:
        if code in RISK_FLAGS and code not in flags:
            flags.append(code)

    if len(provenance) != len(ids) or (ids and not provenance):
        add("generation_error")
    if any(_SENDER_PLACEHOLDER.match(name) for name in names) or any(
        not name or name in {"未知", "Unknown", "?"} for name in names
    ):
        add("unresolved_sender")
    if provenance and media_count and not text_bodies:
        add("media_only")
    if message_count < 2:
        add("fragmented")
    if text_bodies and text_chars < 60:
        add("low_text_density")
    if media_count and image_context_count == 0 and text_chars < 120:
        add("context_missing")
    if confidence in {"uncertain", "draft"}:
        add("low_confidence")

    uncertainties: list[str] = []
    for item in _as_list(payload.get("uncertainties")) + _as_list(payload.get("open_questions")):
        value = _text(item)
        if value and value not in uncertainties:
            uncertainties.append(value)
    uncertainties = uncertainties[:5]

    overlap: list[str] = []
    if brief:
        own_label = _text(draft.get("label"))
        owners: dict[str, list[str]] = {}
        for other in _as_list(brief.get("drafts")):
            if not isinstance(other, dict):
                continue
            other_label = _text(other.get("label"))
            if not other_label or other_label == own_label:
                continue
            for message_id in _as_list(other.get("message_ids")):
                owners.setdefault(str(message_id), []).append(other_label)
        for message_id in ids:
            for label in owners.get(str(message_id), []):
                if label not in overlap:
                    overlap.append(label)
    if overlap:
        add("overlap_draft")
        add("duplicate")

    if flags:
        triage = "high" if any(flag in HIGH_RISK_FLAGS for flag in flags) else "medium"
    elif uncertainties:
        triage = "medium"
    else:
        triage = "low"

    evidence: list[dict[str, str]] = []
    shown = provenance
    if len(shown) > 4:
        shown = provenance[:2] + provenance[-2:]
    for item in shown:
        body = _text(item.get("body"))
        row: dict[str, str] = {
            "ts": _text(item.get("ts")),
            "clock": _clock(_text(item.get("ts"))),
            "sender": _text(item.get("sender_name") or item.get("sender_alias") or item.get("sender") or "未知"),
            "kind": _text(item.get("kind")),
            "body": _excerpt(body),
        }
        if item.get("image_context"):
            row["image_context"] = _excerpt(_text(item.get("image_context")), 260)
        evidence.append(row)

    focus: list[str] = []
    for flag in flags:
        focus.append(RISK_FLAGS[flag])
    for value in uncertainties:
        if value not in focus:
            focus.append(value)
    if not focus:
        focus = ["快速確認：單一話題、人物／指代正確、值得長期記住。"]

    return {
        "label": _text(draft.get("label")),
        "draft_id": _text(draft.get("id")),
        "title": _text(payload.get("title")),
        "status": _text(review.get("status") or draft.get("status") or "pending"),
        "triage": triage,
        "confidence": confidence,
        "message_count": message_count,
        "text_chars": text_chars,
        "media_count": media_count,
        "image_context_count": image_context_count,
        "window_start": _text(draft.get("window_start")),
        "window_end": _text(draft.get("window_end")),
        "risk_flags": flags,
        "uncertainties": uncertainties,
        "overlap_with": overlap,
        "review_focus": focus,
        "checklist": _build_checklist(draft, flags, overlap),
        "evidence": evidence,
    }


def build_review_cards(brief: dict[str, Any]) -> list[dict[str, Any]]:
    drafts = [item for item in _as_list(brief.get("drafts")) if isinstance(item, dict)]
    return [build_review_card(draft, brief=brief) for draft in drafts]


def summarize_review_cards(cards: list[dict[str, Any]]) -> dict[str, Any]:
    triage = Counter(card["triage"] for card in cards)
    flags = Counter(flag for card in cards for flag in card["risk_flags"])
    reviewed = sum(1 for card in cards if card["status"] != "pending")
    return {
        "total": len(cards),
        "pending": sum(1 for card in cards if card["status"] == "pending"),
        "reviewed": reviewed,
        "triage": dict(triage),
        "flags": dict(flags),
    }


def render_review_cards(cards: list[dict[str, Any]], brief: dict[str, Any]) -> str:
    summary = summarize_review_cards(cards)
    lines: list[str] = [
        f"# Review cards - {brief.get('date', '')}",
        "",
        "**FILE-ONLY REVIEW SURFACE - no DB writes, no auto-approval.**",
        "",
        f"- Chat: {brief.get('chat', '')}",
        f"- Window: {(brief.get('window') or {}).get('start', '')} -> {(brief.get('window') or {}).get('end', '')}",
        f"- Drafts: {summary['total']} (pending: {summary['pending']}, reviewed: {summary['reviewed']})",
        f"- Triage: low={summary['triage'].get('low', 0)}, "
        f"medium={summary['triage'].get('medium', 0)}, "
        f"high={summary['triage'].get('high', 0)}",
        "",
        "> Risk flags and uncertainties are **signals for review**, not decisions.",
        "",
    ]
    if summary["flags"]:
        lines.extend(["**Flag summary**", ""])
        for code, count in sorted(summary["flags"].items(), key=lambda item: (-item[1], item[0])):
            lines.append(f"- {code}: {count} ({RISK_FLAGS.get(code, code)})")
        lines.append("")

    for card in cards:
        lines.extend([
            "---",
            "",
            f"## {card['label']} - {card['title'] or '（無標題）'}",
            "",
            f"- status: **{card['status']}**",
            f"- triage: **{card['triage']}**",
            f"- messages: {card['message_count']} · text chars: {card['text_chars']} · "
            f"media: {card['media_count']} · confidence: {card['confidence']}",
            f"- window: {card['window_start']} -> {card['window_end']}",
            "",
        ])
        if card["risk_flags"]:
            lines.extend([
                "**Risk flags**",
                "",
                *[f"- {code} - {RISK_FLAGS.get(code, code)}" for code in card["risk_flags"]],
                "",
            ])
        else:
            lines.extend(["**Risk flags**: （無）", ""])
        if card["uncertainties"]:
            lines.extend([
                "**Uncertainties**",
                "",
                *[f"- {item}" for item in card["uncertainties"]],
                "",
            ])
        else:
            lines.extend(["**Uncertainties**: （無）", ""])
        if card["overlap_with"]:
            lines.extend([f"**Overlapping drafts**: {', '.join(card['overlap_with'])}", ""])

        lines.extend(["**Review checklist**", ""])
        for item in card["checklist"]:
            mark = "[x]" if item["status"] == "pass" else ("[!]" if item["status"] == "fail" else "[ ]")
            suffix = " (" + item["status"] + ")" if item["status"] != "human" else ""
            lines.append(f"- {mark} {item['question']}{suffix}")
        lines.append("")

        if card["evidence"]:
            lines.extend(["**Key messages**", ""])
            for item in card["evidence"]:
                lines.append(f"- {item['clock']} **{item['sender']}** ({item['kind']}): {item['body']}")
                if item.get("image_context"):
                    lines.append(f"  - image_context: {item['image_context']}")
            lines.append("")

        lines.extend([
            "**Review commands**",
            "",
            "~~~text",
            f"approve {card['label']}",
            f"reject {card['label']} reason=<code>",
            f"needs_revision {card['label']} reason=<code>",
            "~~~",
            "",
            "Available reason codes: " + ", ".join(RISK_FLAGS),
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"
