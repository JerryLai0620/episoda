"""Orthogonal dual-axis Critic Gate between drafted Episodes and persistence.

Axis 1 — Risk / Safety (Human Review):
    Any high-risk signal (``fact_conflict``, ``attribution_conflict``, failed
    ``attribution`` or ``safety`` gate, ``soul``/``decision``/``inferred`` topic,
    ``decision_flip``, or ``TIER_HUMAN_CODES``) routes unconditionally to
    ``human`` (``needs_revision``), regardless of confidence or chat origin.

Axis 2 — Value / Confidence (Drop / Park / Provisional / Auto-Approve):
    Safe chatter that clears Axis 1 never floods the human review queue:
    - ``drop``: deterministic pure noise, media-only, or entity-free group chatter.
    - ``park``: high-confidence entity-free low-value DM or empty transcript.
    - ``provisional``: safe chatter with concrete clues, low confidence, or soft
      gate miss (recallable with governance penalty, excluded from distillation).
    - ``auto_approve``: routine facts passing all gates at >= ``AUTO_CONFIDENCE``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .review import HIGH_RISK_FLAGS, REVIEW_GATES, RISK_FLAGS

DROP = "drop"
AUTO_APPROVE = "auto_approve"
PROVISIONAL = "provisional"
HUMAN = "human"
PARK = "park"
DISPOSITIONS: tuple[str, ...] = (DROP, AUTO_APPROVE, PROVISIONAL, HUMAN, PARK)

DISPOSITION_LABELS: dict[str, str] = {
    DROP: "Drop (excluded from Episodes)",
    AUTO_APPROVE: "Auto-Approve (auto:1, 7-day retractable)",
    PROVISIONAL: "Provisional (recallable with penalty, not distilled)",
    HUMAN: "Human Review (needs_revision)",
    PARK: "Park (low-value DM, no Episode, not queued)",
}

ROUTINE_FACT = "routine_fact"
MINOR_EVENT = "minor_event"
PREFERENCE_DETAIL = "preference_detail"
SOUL = "soul"
DECISION = "decision"
INFERRED = "inferred"
UNKNOWN_TOPIC = "unknown"

TOPICS: tuple[str, ...] = (
    ROUTINE_FACT, MINOR_EVENT, PREFERENCE_DETAIL, SOUL, DECISION, INFERRED,
    UNKNOWN_TOPIC,
)

AUTO_TOPICS: frozenset[str] = frozenset({ROUTINE_FACT, MINOR_EVENT, PREFERENCE_DETAIL})
PROTECTED_TOPICS: frozenset[str] = frozenset({SOUL, DECISION, INFERRED})

CRITIC_CODES: dict[str, str] = {
    "routine": "低風險日常資訊，五關全過，可以自動通過",
    "no_information": "打招呼／收線／確認，冇任何可記嘅事",
    "fact_conflict": "同現有記憶矛盾（同一件事兩種講法）",
    "uncertain_detail": "人名、地點、數字或日期唔肯定，唔可以當事實",
    "protected_topic": "涉及身份、決定或推測，必須人手判斷",
}

KNOWN_CODES: frozenset[str] = frozenset(RISK_FLAGS) | frozenset(CRITIC_CODES)
DROP_CODES: frozenset[str] = frozenset({"no_information", "low_value", "media_only", "meme_only"})
SAFE_CODE = "routine"

MIN_CONFIDENCE = 0.55
AUTO_CONFIDENCE = 0.78

PROTECTED_KINDS: frozenset[str] = frozenset({"soul", "decision", "owner_profile", "policy"})
TIER_HUMAN_CODES: frozenset[str] = frozenset({
    "fact_conflict", "entity_error", "sensitive", "protected_topic",
    "duplicate", "decision_flip", "generation_error",
})
PROVISIONAL_CODES: frozenset[str] = frozenset({
    "uncertain_detail", "fragmented", "context_missing", "low_confidence",
    "no_closure", "multi_topic",
})

MIN_AUTO_CHARS = 40
SHORT_BLOCK_CHARS = 80
MOSTLY_NOISE_RATIO = 0.5
MAX_AUTO_SOURCE_RATIO = 12.0
GROUP_DROP_CONFIDENCE = 0.85

AUTO_TAG = "auto:1"
AUTO_REVIEWER = "critic"
AUTO_WINDOW_DAYS = 7

GATE_CODES: dict[str, str] = {
    "boundary": "fragmented",
    "completeness": "context_missing",
    "attribution": "entity_error",
    "value": "low_value",
    "novelty": "duplicate",
    "safety": "sensitive",
}

GATE_NAMES: tuple[str, ...] = tuple(name for name, _ in REVIEW_GATES)

_NOISE_TOKENS: tuple[str, ...] = (
    "早晨", "早安", "早唞", "早抖", "晚安", "夜安", "拜拜", "再見", "再会",
    "bye", "byebye", "goodnight", "good night", "gn", "night",
    "hello", "hi", "hey", "嗨", "喂", "你好", "哈囉", "哈罗",
    "ok", "okay", "k", "好", "好呀", "好的", "收到", "明白", "知道", "了解",
    "嗯", "嗯嗯", "哦", "啊", "呀", "係", "係呀", "冇問題", "無問題",
    "唔該", "唔該晒", "多謝", "多謝晒", "謝謝", "謝謝你", "多謝你",
    "thanks", "thank you", "thx", "ty",
    "哈哈", "哈哈哈", "haha", "hahaha", "hhh", "笑", "笑死",
    "在嗎", "喺嗎", "得閒嗎", "得閒?", "?", "??", "！", "!",
    "加油", "慢慢", "慢", "得", "ok la", "ok啦", "好啦", "好嘅",
    "講住咁多", "講住", "遲啲傾", "下次傾", "得閒再傾", "唔阻你", "收線",
    "我走先", "走先", "sleep", "sweet dreams", "see you", "cu", "later",
)

_FILLER = re.compile(
    r"[\s\.,!?！？。，、~～··…\-—_()（）\[\]【】\"'“”‘’:/\\|]+"
)
_POLITE = re.compile(r"(呀|啦|喇|啊|哦|嘅|呢|囉|喎|吖|嘛|吧|囉喎|添|先)$")
_LINE = re.compile(
    r"^\[[^\]]*\]\s*"
    r"(?:→|←|->|<-|in|out|I|O|received|sent|rx|tx)?\s*"
    r"[^:]{0,40}:\s*(?P<body>.*)$",
    re.IGNORECASE,
)
_MEDIA = re.compile(
    r"^\[(?:image|video|audio|voice|sticker|document|media|gif|photo)\]$",
    re.IGNORECASE,
)
_GROUP_HEADER = re.compile(
    r"^\[(?:群組|群组|group)\s*[：:]\s*[^\]]*\]$",
    re.IGNORECASE,
)
_ALNUM = re.compile(r"[0-9a-zA-Z\u3400-\u4dbf\u4e00-\u9fff]")


def message_bodies(transcript: str) -> list[str]:
    """Split a block transcript into message bodies."""
    bodies: list[str] = []
    for raw in str(transcript or "").splitlines():
        line = raw.strip()
        if not line or _GROUP_HEADER.match(line):
            continue
        match = _LINE.match(line)
        bodies.append((match.group("body") if match else line).strip())
    return bodies


def is_noise_message(body: str) -> bool:
    """True when one message carries no memorable content."""
    text = _FILLER.sub("", str(body or "")).lower()
    if not text:
        return True
    if _MEDIA.match(str(body or "").strip()):
        return True
    if not _ALNUM.search(text):
        return True
    stripped = text
    for _ in range(3):
        smaller = _POLITE.sub("", stripped)
        if smaller == stripped:
            break
        stripped = smaller
    if stripped in _NOISE_TOKENS or text in _NOISE_TOKENS:
        return True
    for token in _NOISE_TOKENS:
        if len(token) >= 3 and stripped.startswith(token) and len(stripped) <= len(token) + 2:
            return True
    return False


@dataclass(frozen=True)
class Signals:
    """Deterministic shape of the source conversation."""

    messages: int
    chars: int
    noise_only: bool
    media_only: bool
    noise_ratio: float = 0.0
    group: bool = False

    @property
    def mostly_noise(self) -> bool:
        return (
            not self.noise_only
            and self.noise_ratio >= MOSTLY_NOISE_RATIO
            and self.chars < SHORT_BLOCK_CHARS
        )

    @property
    def empty(self) -> bool:
        return self.messages == 0 or self.chars == 0


def signals_from_transcript(transcript: str, *, group: bool = False) -> Signals:
    bodies = message_bodies(transcript)
    chars = sum(len(body) for body in bodies)
    if not bodies:
        return Signals(
            messages=0, chars=0, noise_only=False, media_only=False, group=group
        )
    noise = [is_noise_message(body) for body in bodies]
    media = [bool(_MEDIA.match(body)) for body in bodies]
    return Signals(
        messages=len(bodies),
        chars=chars,
        noise_only=all(noise),
        media_only=all(media),
        noise_ratio=sum(1 for flag in noise if flag) / len(bodies),
        group=group,
    )


@dataclass(frozen=True)
class Assessment:
    """Validated critic output prior to policy triage."""

    topic: str = UNKNOWN_TOPIC
    reason_code: str = "low_confidence"
    confidence: float = 0.0
    gates: Mapping[str, bool] = field(default_factory=dict)
    fact_conflict: bool = False
    uncertain_detail: bool = False
    attribution_conflict: bool = False
    note: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)

    @property
    def failed_gates(self) -> tuple[str, ...]:
        return tuple(name for name in GATE_NAMES if not self.gates.get(name, False))


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    return text in {"true", "yes", "y", "1", "pass", "passed", "ok", "好"}


def _as_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number > 1.0:
        number = number / 100.0 if number <= 100.0 else 1.0
    return max(0.0, min(1.0, number))


def _as_code(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in KNOWN_CODES else "low_confidence"


def _as_topic(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if text in TOPICS else UNKNOWN_TOPIC


def coerce_assessment(raw: Mapping[str, Any] | None) -> Assessment:
    """Validate a critic answer; missing gates count as failed."""
    data = dict(raw or {})
    gates_raw = data.get("gates")
    gates: dict[str, bool] = {}
    if isinstance(gates_raw, Mapping):
        for name in GATE_NAMES:
            gates[name] = _as_bool(gates_raw.get(name))
    elif isinstance(gates_raw, (list, tuple)):
        passed = {str(item).strip().lower() for item in gates_raw}
        for name in GATE_NAMES:
            gates[name] = name in passed
    else:
        gates = {name: False for name in GATE_NAMES}
    topic = _as_topic(data.get("topic"))
    code = _as_code(data.get("reason_code"))
    if code == "no_information" and topic != UNKNOWN_TOPIC:
        topic = UNKNOWN_TOPIC
    return Assessment(
        topic=topic,
        reason_code=code,
        confidence=_as_confidence(data.get("confidence")),
        gates=gates,
        fact_conflict=_as_bool(data.get("fact_conflict")),
        uncertain_detail=_as_bool(data.get("uncertain_detail")),
        attribution_conflict=_as_bool(data.get("attribution_conflict")),
        note=str(data.get("note") or data.get("reason") or "")[:400],
        raw=data,
    )


_ENTITY_PATTERNS = (
    re.compile(r"\d"),
    re.compile(r"[A-Za-z]{2,}"),
    re.compile(r"阿[\u4e00-\u9fff]"),
    re.compile(r"[\u4e00-\u9fff]{1,2}(哥|姐|叔|姨|嬸|伯|仔|生|太|Sir)"),
    re.compile(
        r"[\u4e00-\u9fff]{2,4}(區|街|道|邨|村|港|站|大廈|中心|商場|公園|餐廳|酒樓|茶記|公司|學校|大學|醫院)"
    ),
    re.compile(r"(星期|禮拜|週)[一二三四五六日天]"),
    re.compile(r"[一二三四五六七八九十百千萬兩]\s*(蚊|元|點|歲|樓|月|號|公里|km)"),
)

_CONCRETE = frozenset("""
    台北 台中 高雄 香港 九龍 新界 東京 大阪 京都 首爾 曼谷 新加坡 倫敦 巴黎 紐約 溫哥華 悉尼
    豐田 本田 日產 寶馬 平治 奧迪 福士 特斯拉 現代 起亞 鈴木 富士
""".split())


def has_entities(text: str) -> bool:
    """True when the drafted Episode names a concrete entity."""
    body = str(text or "")
    if not body.strip():
        return False
    if any(word in body for word in _CONCRETE):
        return True
    return any(pattern.search(body) for pattern in _ENTITY_PATTERNS)


def _group_chatter_drop(
    assessment: Assessment, signals: Signals, episode_text: str
) -> bool:
    """Group-only: allow confident ``low_value`` drop only when entity-free."""
    if not signals.group or signals.empty:
        return False
    if assessment.reason_code != "low_value":
        return False
    if assessment.confidence < GROUP_DROP_CONFIDENCE:
        return False
    if set(assessment.failed_gates) - {"value"}:
        return False
    return not has_entities(episode_text)


@dataclass(frozen=True)
class Verdict:
    """Triage disposition with structured explanation."""

    disposition: str
    reason_code: str
    confidence: float
    topic: str
    review_decision: str = ""
    tags: tuple[str, ...] = ()
    note: str = ""
    signals: Signals | None = None

    @property
    def writes_episode(self) -> bool:
        return self.disposition not in (DROP, PARK)

    def as_dict(self) -> dict[str, Any]:
        return {
            "disposition": self.disposition,
            "label": DISPOSITION_LABELS.get(self.disposition, self.disposition),
            "reason_code": self.reason_code,
            "reason": RISK_FLAGS.get(self.reason_code) or CRITIC_CODES.get(
                self.reason_code, ""
            ),
            "confidence": round(self.confidence, 3),
            "topic": self.topic,
            "review_decision": self.review_decision,
            "tags": list(self.tags),
            "note": self.note,
            "messages": self.signals.messages if self.signals else 0,
            "chars": self.signals.chars if self.signals else 0,
        }


def _human(
    assessment: Assessment, code: str, note: str, signals: Signals | None = None
) -> Verdict:
    return Verdict(
        disposition=HUMAN,
        reason_code=code if code in KNOWN_CODES else "low_confidence",
        confidence=assessment.confidence,
        topic=assessment.topic,
        review_decision="needs_revision",
        note=note,
        signals=signals,
    )


def _provisional(
    assessment: Assessment, code: str, note: str, signals: Signals | None = None
) -> Verdict:
    return Verdict(
        disposition=PROVISIONAL,
        reason_code=code if code in KNOWN_CODES else "uncertain_detail",
        confidence=assessment.confidence,
        topic=assessment.topic,
        review_decision="provisional",
        note=note,
        signals=signals,
    )


def _gate_code(assessment: Assessment, failed: tuple[str, ...]) -> str:
    code = assessment.reason_code
    if code in RISK_FLAGS and code != "low_value":
        return code
    return GATE_CODES.get(failed[0], "low_confidence")


FLIP_WORDS: tuple[str, ...] = (
    "決定", "更正", "糾正", "其實係", "其實是", "以後", "唔再", "不再", "記住",
)


def flip_word(text: str) -> str:
    """Return the first state-flip keyword in ``text``, or ``""``."""
    for word in FLIP_WORDS:
        if word in text:
            return word
    return ""


def _has_concrete(text: str) -> bool:
    body = str(text or "")
    if re.search(r"[0-9]", body):
        return True
    if re.search(r"[A-Za-z]{3,}", body):
        return True
    return bool(flip_word(body))


def _high_risk_reason(
    assessment: Assessment,
    signals: Signals,
    *,
    episode_text: str = "",
    kind: str = "",
) -> tuple[str, str] | None:
    """Axis 1: high-risk or protected signals requiring human review."""
    if assessment.fact_conflict:
        return "fact_conflict", "同現有記憶矛盾，需要人工判斷邊個版本為準。"
    if assessment.attribution_conflict:
        return (
            "entity_error",
            "發話人歸屬衝突：把不同成員的發言或物件歸屬成同一個人，需要人工核對。",
        )
    if str(kind or "").strip().lower() in PROTECTED_KINDS:
        return "protected_topic", f"kind={kind}，必須人工覆核。"
    if assessment.topic in PROTECTED_TOPICS:
        return "protected_topic", f"topic={assessment.topic}，必須人工覆核。"
    if assessment.reason_code in TIER_HUMAN_CODES:
        return assessment.reason_code, f"高風險旗標 {assessment.reason_code}，交由人工覆核。"
    word = flip_word(episode_text)
    if word:
        return "decision_flip", f"Episode 含「{word}」，需人工確認是否 supersede 舊記憶。"
    if not assessment.gates.get("attribution", False):
        return _gate_code(assessment, ("attribution",)), "未過 attribution gate，交由人工核對。"
    if not assessment.gates.get("safety", False):
        return _gate_code(assessment, ("safety",)), "未過 safety gate，交由人工核對。"
    if (
        assessment.reason_code in HIGH_RISK_FLAGS
        and assessment.reason_code not in PROVISIONAL_CODES
        and assessment.reason_code not in DROP_CODES
    ):
        return assessment.reason_code, "critic 標記風險旗標。"
    return None


def decide(
    assessment: Assessment,
    signals: Signals,
    *,
    episode_text: str = "",
    kind: str = "",
) -> Verdict:
    """Map an assessment onto orthogonal axes: Risk (Human) vs Value/Confidence."""
    risk = _high_risk_reason(assessment, signals, episode_text=episode_text, kind=kind)
    if risk is not None:
        return _human(assessment, risk[0], risk[1], signals)

    if signals.noise_only or signals.media_only:
        if assessment.reason_code in DROP_CODES or assessment.topic in AUTO_TOPICS:
            code = assessment.reason_code
            if code not in DROP_CODES:
                code = "media_only" if signals.media_only else "no_information"
            return Verdict(
                disposition=DROP,
                reason_code=code,
                confidence=assessment.confidence,
                topic=assessment.topic,
                note=assessment.note or "沒有資訊量的對話。",
                signals=signals,
            )
    elif signals.mostly_noise and assessment.reason_code in DROP_CODES:
        return Verdict(
            disposition=DROP,
            reason_code=assessment.reason_code,
            confidence=assessment.confidence,
            topic=assessment.topic,
            note=assessment.note or "短對話以寒暄為主。",
            signals=signals,
        )
    if assessment.reason_code in DROP_CODES:
        if signals.empty:
            return Verdict(
                disposition=PARK,
                reason_code="low_value",
                confidence=assessment.confidence,
                topic=assessment.topic,
                note=(assessment.note or "低價值／空對話。")
                + "（park：不寫入 Episode、不入覆核隊列）",
                signals=signals,
            )
        if assessment.reason_code in {"no_information", "media_only", "meme_only"}:
            return Verdict(
                disposition=DROP,
                reason_code=assessment.reason_code,
                confidence=assessment.confidence,
                topic=assessment.topic,
                note=assessment.note or "無資訊量的對話，直接丟棄。",
                signals=signals,
            )
        if assessment.confidence < MIN_CONFIDENCE:
            return Verdict(
                disposition=DROP,
                reason_code="low_value",
                confidence=assessment.confidence,
                topic=assessment.topic,
                note=(assessment.note or "低價值且信心不足，不值得長期記憶。")
                + f"（low_value confidence {assessment.confidence:.2f} < {MIN_CONFIDENCE:.2f} 自動丟棄）",
                signals=signals,
            )
        if _group_chatter_drop(assessment, signals, episode_text):
            return Verdict(
                disposition=DROP,
                reason_code="low_value",
                confidence=assessment.confidence,
                topic=assessment.topic,
                note=(assessment.note or "群組閒聊，無可記錄事實。")
                + "（群組 low_value 自動丟棄：無數字／日期／專名）",
                signals=signals,
            )
        if (
            not signals.group
            and assessment.reason_code == "low_value"
            and assessment.confidence >= 0.9
            and not _has_concrete(episode_text)
        ):
            return Verdict(
                disposition=PARK,
                reason_code="low_value",
                confidence=assessment.confidence,
                topic=assessment.topic,
                note=(assessment.note or "低價值／空對話。")
                + "（park：不寫入 Episode、不入覆核隊列）",
                signals=signals,
            )
        return _provisional(
            assessment,
            assessment.reason_code,
            assessment.note or "安全低價值對話（含具體線索），納入暫准記憶。",
            signals,
        )

    if assessment.confidence < MIN_CONFIDENCE:
        return _provisional(
            assessment,
            "low_confidence",
            f"confidence {assessment.confidence:.2f} < {MIN_CONFIDENCE:.2f}，安全對話納入暫准記憶。",
            signals,
        )

    if not assessment.gates.get("value", False):
        return _provisional(
            assessment,
            _gate_code(assessment, ("value",)),
            "未過 value gate（安全日常對話），納入暫准記憶。",
            signals,
        )

    if signals.chars < MIN_AUTO_CHARS and not assessment.uncertain_detail and assessment.reason_code == SAFE_CODE:
        return _provisional(
            assessment,
            "low_text_density",
            f"對話只有 {signals.chars} 字，納入暫准記憶而非自動通過。",
            signals,
        )

    if assessment.uncertain_detail:
        return _provisional(
            assessment,
            "uncertain_detail",
            assessment.note or "次要細節口語模糊，納入暫准記憶（provisional）。",
            signals,
        )
    if assessment.reason_code in PROVISIONAL_CODES:
        return _provisional(
            assessment,
            assessment.reason_code,
            assessment.note or f"{assessment.reason_code}，納入暫准記憶（provisional）。",
            signals,
        )
    failed = assessment.failed_gates
    if failed:
        return _provisional(
            assessment,
            _gate_code(assessment, failed),
            "軟性門檻未過（" + "、".join(failed) + "），納入暫准記憶。",
            signals,
        )
    if assessment.confidence < AUTO_CONFIDENCE:
        return _provisional(
            assessment,
            "low_confidence",
            f"confidence {assessment.confidence:.2f} 介於 {MIN_CONFIDENCE:.2f}–{AUTO_CONFIDENCE:.2f}，納入暫准記憶。",
            signals,
        )
    if assessment.reason_code != SAFE_CODE or assessment.topic not in AUTO_TOPICS:
        return _provisional(
            assessment,
            assessment.reason_code,
            f"topic={assessment.topic}／code={assessment.reason_code}，納入暫准記憶。",
            signals,
        )

    return Verdict(
        disposition=AUTO_APPROVE,
        reason_code=SAFE_CODE,
        confidence=assessment.confidence,
        topic=assessment.topic,
        review_decision="approved",
        tags=(AUTO_TAG,),
        note=assessment.note or "低風險日常資訊。",
        signals=signals,
    )


CRITIC_SYSTEM = (
    "You are Episoda's memory reviewer. Output one JSON object only without markdown fences. "
    "Be strict and conservative: route uncertain or risky items to human review."
)

_TOPIC_LIST = " / ".join(TOPICS)
_CODE_LIST = " / ".join(sorted(KNOWN_CODES))
_GATE_LIST = "\n".join(f"- {name}: {question}" for name, question in REVIEW_GATES)

CRITIC_SCHEMA: dict[str, Any] = {
    "topic": "one of: " + _TOPIC_LIST,
    "reason_code": "one of: " + _CODE_LIST,
    "confidence": "float between 0.0 and 1.0, e.g. 0.82",
    "gates": {name: True for name in GATE_NAMES},
    "fact_conflict": False,
    "uncertain_detail": False,
    "attribution_conflict": False,
    "note": "short explanation (<= 40 chars)",
}

CRITIC_RULES = """Rules:
1. Choose one fixed topic (routine_fact, minor_event, preference_detail, soul, decision, inferred, unknown).
2. Answer all six gates as booleans.
3. Choose one reason_code from the controlled vocabulary.
4. fact_conflict, uncertain_detail, and attribution_conflict are strict booleans.
5. Lower confidence (<0.55) whenever speaker identity, numbers, or facts are uncertain."""


def _schema_text() -> str:
    return json.dumps(CRITIC_SCHEMA, ensure_ascii=False, indent=2)


def critic_prompt(*, transcript: str, episode: Mapping[str, Any], context: Any = ()) -> str:
    """Build the critic prompt for a drafted Episode and its source transcript."""
    title = str(episode.get("title") or "")
    summary = str(episode.get("narrative_summary") or "")
    thought = str(episode.get("subjective_thought") or "")
    sections = episode.get("sections") if isinstance(episode.get("sections"), Mapping) else {}
    body = "\n".join(
        f"【{key}】{str(sections.get(key) or '').strip()}"
        for key in ("content", "thread", "understanding", "response")
    )
    parts = [
        "Evaluate the drafted Episode summary against its source transcript.",
        "",
        "Output JSON matching this schema:",
        _schema_text(),
        "",
        CRITIC_RULES,
        "",
        "Rubric gates:",
        _GATE_LIST,
    ]
    existing = [row for row in (context or ()) if row]
    if existing:
        parts.extend(["", "Existing related memories (for duplicate/conflict checks):"])
        for row in existing:
            parts.append(
                f"- {row.get('title') or ''}: {row.get('narrative') or row.get('narrative_summary') or ''}"
            )
    parts.extend([
        "",
        "Drafted Episode:",
        f"title: {title}",
        f"narrative_summary: {summary}",
        f"subjective_thought: {thought}",
        body,
        "",
        "Source transcript:",
        "<<<",
        str(transcript or ""),
        ">>>",
    ])
    return "\n".join(parts)
