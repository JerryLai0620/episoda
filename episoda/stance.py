"""Single write gate for runtime control state and Episode memory."""
from __future__ import annotations

import functools
import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from .config import ACTOR, FORGET_GRACE_DAYS, iso, nightly, now
from .drafts import DraftChecksumError, draft_checksum, parse_message_ids
from .emotion import detect_mood
from .episode import Block, Episode, RawEvent, parse_anchors
from .episode_format import require_episode
from .meters import Bands, Meters, distill
from .policy import StancePolicy
from .promotion import PromotionPolicy, _is_group_chat
from .semantic import (
    ANALYSIS_INTENTS,
    ANALYSIS_SAFETIES,
    ANALYSIS_URGENCIES,
    Analysis,
    SemanticAnalyzer,
    sanitize_analysis,
)
from .situations import coerce_situation_class
from .store import Store
from .tone import Delivery, delivery_for

logger = logging.getLogger(__name__)


def _memory_write(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self.store.write_lock():
            return fn(self, *args, **kwargs)

    return wrapper


REDACTIONS = (
    (re.compile(r"\b(?:\+?852[- ]?)?[2-9]\d{3}[- ]?\d{4}\b"), "[PHONE]"),
    (re.compile(r"\b[A-Z]{1,3}[- ]?\d{2,4}[- ]?[A-Z]?\b"), "[PLATE]"),
    (re.compile(r"\b\d{1,3}(?:\.[0-9]+){3}\b"), "[ADDRESS]"),
)


def redact(text: str) -> str:
    out = text
    for rx, repl in REDACTIONS:
        out = rx.sub(repl, out)
    return out


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def clean_json(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {str(key): clean_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value))


@dataclass(frozen=True)
class Appraisal:
    text: str
    is_group: bool
    addressed: bool
    intent: str
    urgency: str
    safety: str
    question: bool
    markers: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Decision:
    action: str
    tone: str
    reason: str
    state: str
    appraisal: Appraisal
    reply: str | None = None
    capture: bool = False
    provenance: bool = False
    bands: Bands | None = None
    one_line_reason: str = ""
    delivery: Delivery | None = None

    def as_dict(self) -> dict:
        return {
            "action": self.action,
            "tone": self.tone,
            "reason": self.reason,
            "state": self.state,
            "reply": self.reply,
            "capture": self.capture,
            "provenance": self.provenance,
            "bands": self.bands.as_dict() if self.bands else None,
            "one_line_reason": self.one_line_reason,
            "delivery": self.delivery.as_dict() if self.delivery else None,
            "appraisal": {
                "is_group": self.appraisal.is_group,
                "addressed": self.appraisal.addressed,
                "intent": self.appraisal.intent,
                "urgency": self.appraisal.urgency,
                "safety": self.appraisal.safety,
                "question": self.appraisal.question,
            },
        }


def block_id_for(prefix: str, chat: str, stamp: str, event_id: str = "") -> str:
    return f"{prefix}{now().strftime('%Y%m%d%H%M%S')}_{digest(chat + stamp + event_id)[:8]}"


class Stance:
    """Single write gate for runtime control state, blocks, and Episodes."""

    def __init__(
        self,
        store: Store,
        *,
        actor: str | None = None,
        policy: StancePolicy | None = None,
        promotion_policy: PromotionPolicy | None = None,
        analyzer: SemanticAnalyzer | None = None,
    ):
        self.store = store
        self.actor = actor or ACTOR
        self.policy = policy or StancePolicy()
        self.promotion_policy = promotion_policy or PromotionPolicy()
        self.analyzer = analyzer
        self._analysis_cache: dict[tuple[str, tuple[str, ...]], Analysis] = {}

    def appraise(self, text: str, is_group: bool = False, addressed: bool | None = None) -> Appraisal:
        policy = self.policy.appraisal
        clean = (text or "").strip()
        lowered = clean.lower()
        markers = tuple(m for m in policy.address_markers if m in lowered)
        if addressed is None:
            addressed = (not is_group) or bool(markers) or lowered.startswith("@")
        question = any(m in lowered for m in policy.question_markers) or clean.endswith("?")
        if any(w in lowered for w in policy.urgency_markers):
            urgency = "high"
        elif question:
            urgency = "normal"
        else:
            urgency = "low"
        if any(w in lowered for w in policy.sensitive_markers):
            safety = "sensitive"
        elif any(w in lowered for w in policy.injection_markers):
            safety = "injection"
        else:
            safety = "normal"
        if question:
            intent = "question"
        elif any(w in lowered for w in policy.remember_markers):
            intent = "remember"
        elif any(w in lowered for w in policy.control_markers):
            intent = "control"
        elif clean:
            intent = "statement"
        else:
            intent = "empty"
        return Appraisal(clean, is_group, bool(addressed), intent, urgency, safety, question, markers)

    def _cheap_analysis_decided(self, ap: Appraisal) -> bool:
        return (
            ap.safety in ("injection", "sensitive")
            or ap.intent in ("empty", "control", "remember")
            or ap.urgency == "high"
            or ap.question
            or (ap.is_group and not ap.addressed)
        )

    def _recent_context(self, chat: str) -> list[str]:
        block = self.store.open_block(chat, max_gap_seconds=self.policy.block.gap_seconds)
        if block is None:
            return []
        rows = self.store.recent_block_messages(
            block["id"], limit=self.policy.topic.context_messages
        )
        return [str(row.get("body") or "") for row in rows]

    def _analyze(self, text: str, recent_context: list[str]) -> Analysis:
        if self.analyzer is None:
            return Analysis(reason="no-analyzer")
        clean = redact(text or "")
        context = tuple(redact(item or "") for item in recent_context)
        key = (clean, context)
        cached = self._analysis_cache.get(key)
        if cached is not None:
            return cached
        try:
            raw = self.analyzer.analyze(clean, list(context))
        except Exception:
            logger.warning("semantic analyzer failed; using cheap rules", exc_info=True)
            raw = Analysis(reason="analyzer-error")
        analysis = sanitize_analysis(raw)
        if len(self._analysis_cache) >= 64:
            self._analysis_cache.clear()
        self._analysis_cache[key] = analysis
        return analysis

    def _apply_analysis(self, ap: Appraisal, analysis: Analysis) -> Appraisal:
        intent = ap.intent
        if ap.intent == "statement" and analysis.intent in ANALYSIS_INTENTS:
            intent = analysis.intent
        urgency = ap.urgency
        if ap.urgency == "low" and analysis.urgency in ANALYSIS_URGENCIES:
            urgency = analysis.urgency
        safety = ap.safety
        if ap.safety == "normal" and analysis.safety in ANALYSIS_SAFETIES:
            safety = analysis.safety
        question = ap.question or intent == "question"
        return replace(ap, intent=intent, urgency=urgency, safety=safety, question=question)

    def _decide(
        self,
        text: str,
        *,
        is_group: bool = False,
        addressed: bool | None = None,
        chat: str = "unknown",
        source: str = "console",
    ) -> Decision:
        state = self.store.kv_get("runtime_state", "running")
        bulk = self.store.kv_get("bulk_approval", "none")
        ap = self.appraise(text, is_group=is_group, addressed=addressed)
        if state == "killed":
            return Decision("silence", "quiet", "kill switch is engaged", state, ap, provenance=False)
        if state == "paused":
            return Decision("silence", "quiet", "runtime is paused", state, ap, provenance=False)
        if bulk == "pending":
            return Decision("silence", "quiet", "bulk-change approval is pending", state, ap, provenance=False)
        if ap.safety == "injection":
            return Decision("silence", "quiet", "possible prompt injection", state, ap)
        if ap.intent == "empty":
            return Decision("silence", "quiet", "empty input", state, ap)
        if ap.is_group and not ap.addressed:
            return Decision(
                "silence", "quiet", "group message not addressed to assistant",
                state, ap, provenance=True,
            )
        if ap.safety == "sensitive":
            return Decision(
                "speak", "gentle", "sensitive topic: answer carefully",
                state, ap, capture=True,
            )
        if self.analyzer is not None and not self._cheap_analysis_decided(ap):
            analysis = self._analyze(text, self._recent_context(chat))
            ap = self._apply_analysis(ap, analysis)
            if ap.safety == "injection":
                return Decision("silence", "quiet", "possible prompt injection", state, ap)
            if ap.safety == "sensitive":
                return Decision(
                    "speak", "gentle", "sensitive topic: answer carefully",
                    state, ap, capture=True,
                )
        tone = "direct"
        if ap.urgency == "high":
            tone = "urgent"
        elif ap.intent == "question":
            tone = "clear"
        return Decision("speak", tone, "direct or addressed message", state, ap, capture=True)

    def _observations(self, ap: Appraisal, text: str) -> dict[str, float | None]:
        policy = self.policy.appraisal
        lowered = text.lower()
        hostile = any(w in lowered for w in policy.hostile_markers)
        rail = ap.safety == "injection" or hostile
        high_energy = any(mark in text for mark in policy.high_energy_punctuation)
        energy = policy.energy_high if (ap.urgency == "high" or high_energy) else policy.energy_base
        mood = detect_mood(text)
        if mood in ("嬲", "開心", "精神"):
            energy = max(energy, policy.energy_high)
        elif mood in ("低落", "攰"):
            energy = min(energy, policy.energy_low)
        elif "..." in text or "…" in text:
            energy = min(energy, policy.energy_low)
        uncertain = any(w in lowered for w in policy.uncertain_markers)
        confusion = (
            policy.confusion_uncertain
            if uncertain
            else (policy.confusion_question if ap.question else policy.confusion_base)
        )
        defensiveness = policy.defensiveness_rail if rail else policy.defensiveness_base
        return {
            "energy": energy,
            "confusion": confusion,
            "defensiveness": defensiveness,
            "closeness": None,
        }

    def decide(
        self,
        text: str,
        *,
        is_group: bool = False,
        addressed: bool | None = None,
        chat: str = "unknown",
        source: str = "console",
    ) -> Decision:
        decision = self._decide(
            text, is_group=is_group, addressed=addressed, chat=chat, source=source
        )
        meters = Meters.from_dict(self.store.kv_get("meters"))
        obs = self._observations(decision.appraisal, text)
        meters.observe(**obs, source=source)
        self.store.kv_set("meters", meters.as_dict())
        bands = distill(
            meters,
            is_group=decision.appraisal.is_group,
            addressed=decision.appraisal.addressed,
            rail_hit=bool(obs.get("defensiveness") and obs["defensiveness"] >= 0.7),
            text=text,
        )
        self.store.kv_set("stance_last", bands.as_dict())
        delivery = delivery_for(
            text,
            bands.mood,
            is_group=decision.appraisal.is_group,
            addressed=decision.appraisal.addressed,
            intent=decision.appraisal.intent,
            urgency=decision.appraisal.urgency,
            safety=decision.appraisal.safety,
        )
        return replace(
            decision,
            tone=delivery.tone,
            bands=bands,
            one_line_reason=bands.one_line_reason,
            delivery=delivery,
        )

    @_memory_write
    def ingest_message(
        self,
        *,
        text: str,
        chat: str,
        source: str = "console",
        is_group: bool = False,
        addressed: bool = True,
        message_id: str = "",
        sender: str = "",
        sender_name: str = "",
        chat_name: str = "",
        direction: str = "in",
        media: tuple[dict, ...] = (),
        ts: str | None = None,
        reply_to_message_id: str = "",
        reply_to_meta: dict | None = None,
        capture_episode: bool = False,
    ) -> dict:
        if direction != "out":
            self.close_stale_blocks()
        body = redact(text or "")
        stamp = ts or iso()
        event_id = f"ev_{digest(chat + message_id + stamp + body)[:20]}"
        ev = RawEvent(
            id=event_id,
            ts=stamp,
            chat=chat,
            source=source,
            message_id=message_id,
            sender=sender,
            direction=direction,
            kind="text" if body else ("media" if media else "event"),
            body=body,
            media=tuple(media),
            reply_to_message_id=reply_to_message_id,
            reply_to_meta=clean_json(reply_to_meta) if isinstance(reply_to_meta, dict) and reply_to_meta else {},
            sender_name=sender_name,
            chat_name=chat_name,
        )
        inserted = self.store.insert_raw_event(ev)
        if not inserted:
            return {"event": ev.as_row(), "block": None, "duplicate": True}
        if is_group and not addressed and not capture_episode:
            return {"event": ev.as_row(), "block": None, "provenance_only": True}
        gap = 10**9 if direction == "out" else self.policy.block.gap_seconds
        block = self.store.open_block(chat, max_gap_seconds=gap)
        reply_hint = ""
        reply_target = self.store.raw_event_by_message_id(chat, reply_to_message_id)
        if reply_to_message_id:
            if reply_target is None:
                reply_hint = "unresolved"
            else:
                target_block = self.store.block_for_event(reply_target["id"])
                if block is not None and target_block is not None and target_block["id"] == block["id"]:
                    reply_hint = "same_block"
                elif target_block is not None:
                    reply_hint = "prior_block"
                else:
                    reply_hint = "target_without_block"
        shift_reason = ""
        previous_block = None
        if block is not None and direction == "in" and body and reply_hint != "same_block":
            shift_reason = self._topic_shift_reason(block, body)
            if shift_reason:
                previous_block = block["id"]
                self._close_block(previous_block)
                block = None
        if block is None:
            block_id = block_id_for(self.policy.block.block_prefix, chat, stamp, event_id)
            block = self.store.create_block(block_id, chat, stamp)
        self.store.append_block_message(block["id"], event_id, stamp)
        return {
            "event": ev.as_row(),
            "block": block["id"],
            "provenance_only": False,
            "previous_block": previous_block,
            "topic_shift": shift_reason,
            "reply_hint": reply_hint,
            "reply_to_event_id": reply_target["id"] if reply_target else "",
        }

    def _topic_shift_reason(self, block: dict, body: str) -> str:
        policy = self.policy.topic
        rows = self.store.recent_block_messages(block["id"], limit=policy.context_messages)
        if len(rows) < policy.min_messages:
            return ""
        text = (body or "").strip()
        if policy.shift_cue(text):
            return "explicit_cue"
        if len(rows) >= policy.min_drift_messages and len(text) >= policy.min_drift_chars:
            prior = " ".join(str(r.get("body") or "") for r in rows)
            if policy.overlap(text, prior) <= policy.drift_max_overlap:
                return "topic_drift"
        if self.analyzer is not None:
            context = [str(r.get("body") or "") for r in rows]
            analysis = self._analyze(text, context)
            if analysis.topic_shift is True or analysis.same_episode is False:
                return "semantic_shift"
        return ""

    @_memory_write
    def close_stale_blocks(self) -> list[str]:
        block_policy = self.policy.block
        closed: list[str] = []
        for block, reason in self.store.blocks_to_close(
            block_policy.gap_seconds,
            max_messages=block_policy.max_messages,
            max_span_minutes=block_policy.max_span_minutes,
        ):
            if self._close_block(block["id"], reason=reason):
                closed.append(block["id"])
        return closed

    @_memory_write
    def close_block(self, block_id: str) -> bool:
        return self._close_block(block_id, reason="explicit")

    def _render_transcript(self, rows: list[dict], *, chat: str = "") -> str:
        policy = self.policy.block
        lines = [
            policy.transcript_format.format(
                ts=r["ts"],
                direction=r["direction"],
                speaker=(r.get("sender_name") or "").strip() or r["sender"] or r["source"],
                body=r["body"],
            )
            for r in rows
        ]
        if _is_group_chat(chat):
            name = next(
                ((r.get("chat_name") or "").strip() for r in rows if (r.get("chat_name") or "").strip()),
                "",
            )
            if name:
                lines.insert(0, f"[群組：{name}]")
        return "\n".join(lines)

    def _close_block(self, block_id: str, *, reason: str = "") -> bool:
        rows = self.store.close_block(block_id)
        if not rows:
            return False
        policy = self.policy.block
        chat = rows[0]["chat"]
        source = rows[0]["source"]
        started, ended = rows[0]["ts"], rows[-1]["ts"]
        is_group = _is_group_chat(chat)
        transcript = self._render_transcript(rows, chat=chat)
        meters = Meters.from_dict(self.store.kv_get("meters"))
        snapshot = meters.as_dict()
        n = len(rows)
        directions = [r["direction"] for r in rows]
        tone = "mixed" if "out" in directions and "in" in directions else directions[0]
        draft_status, value_reason = self._draft_status(rows)
        draft_id = f"{policy.block_prefix}{block_id}"
        payload = {
            "transcript": transcript,
            "message_count": n,
            "chat": chat,
            "is_group": is_group,
            "chat_name": next(
                ((r.get("chat_name") or "").strip() for r in rows if (r.get("chat_name") or "").strip()),
                "",
            ),
            "source": source,
            "started_at": started,
            "ended_at": ended,
            "meters": snapshot,
            "direction": tone,
            "media_count": sum(1 for r in rows if (r.get("media") or "[]") not in ("", "[]")),
        }
        self.store.write_episode_draft(
            draft_id=draft_id,
            chat=chat,
            window_start=started,
            window_end=ended,
            message_ids=[r["id"] for r in rows],
            status=draft_status,
            model="",
            payload=payload,
        )
        self.store.append_control(
            policy.control_actor,
            policy.close_action,
            chat,
            {
                "block_id": block_id,
                "draft_id": draft_id,
                "messages": n,
                "reason": reason,
                "draft_status": draft_status,
                "value_reason": value_reason,
                "needs_summary": draft_status == "pending_summary",
            },
        )
        return True

    def _draft_status(self, rows: list[dict]) -> tuple[str, str]:
        policy = self.policy.block
        if len(rows) >= policy.min_messages:
            return "pending_summary", "conversation"
        row = rows[0]
        body = str(row["body"] or "").strip()
        if body and self.appraise(body).intent in ("remember", "control"):
            return "pending_summary", "single_remembered"
        if body and (row.get("media") or "[]") not in ("", "[]"):
            return "pending_summary", "single_media_caption"
        return policy.low_value_status, "single_message"

    def process(
        self,
        text: str,
        *,
        is_group: bool = False,
        addressed: bool | None = None,
        chat: str = "unknown",
        source: str = "console",
        message_id: str = "",
        sender: str = "",
        sender_name: str = "",
        chat_name: str = "",
        direction: str = "in",
        media: tuple[dict, ...] = (),
        reply_to_message_id: str = "",
    ) -> Decision:
        decision = self.decide(text, is_group=is_group, addressed=addressed, chat=chat, source=source)
        self.store.record_signal(
            chat=chat,
            is_group=is_group,
            addressed=decision.appraisal.addressed,
            action=decision.action,
            tone=decision.tone,
            reason=decision.reason,
        )
        if decision.provenance:
            clean = redact(text)
            self.store.record_provenance(chat, source, digest(text), clean)
            self.ingest_message(
                text=text, chat=chat, source=source, is_group=is_group,
                addressed=decision.appraisal.addressed, direction=direction,
                message_id=message_id, sender=sender, sender_name=sender_name,
                chat_name=chat_name, media=media, reply_to_message_id=reply_to_message_id,
            )
        if decision.capture and decision.action == "speak":
            self.ingest_message(
                text=text, chat=chat, source=source, is_group=is_group,
                addressed=decision.appraisal.addressed, direction=direction,
                message_id=message_id, sender=sender, sender_name=sender_name,
                chat_name=chat_name, media=media, reply_to_message_id=reply_to_message_id,
            )
        return decision

    # --- memory writes (stance-gated) ---------------------------------
    @_memory_write
    def remember(
        self,
        *,
        title: str,
        body: str,
        kind: str | None = None,
        source: str | None = None,
        confidence: str | None = None,
        tags: tuple[str, ...] = (),
        anchors: tuple[str, ...] = (),
        owner: str | None = None,
        actor: str | None = None,
        allow_pending: bool = False,
        id_prefix: str | None = None,
        supersedes: str = "",
        narrative_summary: str = "",
        subjective_thought: str = "",
        situation_class: str = "",
        validate: bool = True,
        chat: str = "",
        block_id: str = "",
        message_ids: tuple[str, ...] = (),
        started_at: str = "",
        ended_at: str = "",
        start_msg_id: str = "",
        end_msg_id: str = "",
        media_refs: tuple[dict, ...] = (),
        ts: str = "",
    ) -> Episode:
        policy = self.policy.remember
        kind = kind or policy.kind
        source = source or policy.source
        confidence = confidence or policy.confidence
        owner = owner or policy.owner
        actor = actor or policy.actor
        id_prefix = id_prefix or policy.id_prefix
        state = self.store.kv_get("runtime_state", "running")
        if state == "killed":
            raise PermissionError("kill switch is engaged; memory writes blocked")
        if state == "paused":
            raise PermissionError("runtime is paused; memory writes blocked")
        if not allow_pending and self.store.kv_get("bulk_approval", "none") == "pending":
            raise PermissionError("bulk-change approval is pending; memory writes blocked")
        safe_body = redact(body)
        if situation_class and kind == "conversation":
            situation_class = coerce_situation_class(situation_class)
        if validate:
            require_episode(
                body=safe_body,
                kind=kind,
                narrative_summary=narrative_summary,
                subjective_thought=subjective_thought,
            )
        clean_anchors = tuple(
            cleaned
            for item in parse_anchors(anchors)
            for cleaned in (" ".join(redact(item).split()),)
            if cleaned
        )
        stamp = ts or iso()
        ep = Episode(
            id=f"{id_prefix}_{now().strftime('%Y%m%d%H%M%S')}_{digest(title + safe_body + stamp)[:6]}",
            kind=kind,
            owner=owner,
            ts=stamp,
            source=source,
            confidence=confidence,
            title=title,
            body=safe_body,
            tags=tuple(tags),
            block_id=block_id,
            chat=chat,
            message_ids=tuple(str(item) for item in message_ids if str(item)),
            media_refs=tuple(media_refs),
            started_at=started_at,
            ended_at=ended_at,
            start_msg_id=start_msg_id,
            end_msg_id=end_msg_id,
            narrative_summary=narrative_summary,
            subjective_thought=subjective_thought,
            situation_class=situation_class,
            reconciliation_log={"supersedes": supersedes} if supersedes else {},
            anchors=clean_anchors,
        )
        if not self.store.insert_episode(ep):
            raise RuntimeError("episode id collision; retry")
        if supersedes:
            self.store.insert_episode_link(
                from_id=ep.id,
                to_id=supersedes,
                relation="supersedes",
                score=1.0,
                created_by="stance:supersede",
                evidence={"reconciliation": True},
            )
        self.store.append_control(
            actor,
            "remember",
            title,
            {
                "id": ep.id,
                "kind": kind,
                "source": source,
                **({"supersedes": supersedes} if supersedes else {}),
            },
        )
        return ep

    @_memory_write
    def retract_episode(self, episode_id: str, reason: str, *, actor: str | None = None) -> bool:
        who = actor or self.actor
        ok = self.store.retract_episode(episode_id, reason, created_by=who)
        if ok:
            self.store.append_control(who, "retract_episode", episode_id, {"reason": reason})
        return ok

    def promote_draft(
        self,
        draft: dict[str, Any],
        *,
        expected_checksum: str | None = None,
        reviewer: str | None = None,
        note: str = "",
        emotion_factor: dict[str, Any] | None = None,
        promotion_policy: PromotionPolicy | None = None,
    ) -> dict[str, Any]:
        if not isinstance(draft, dict):
            raise TypeError("draft must be a mapping")
        draft_id = str(draft.get("id") or "").strip()
        label = str(draft.get("label") or draft_id or "?")
        if not draft_id:
            raise ValueError("draft.id is required")

        actual_checksum = draft_checksum(draft)
        if not expected_checksum:
            raise DraftChecksumError(
                "expected_checksum is required; compute it with episoda.drafts.draft_checksum(draft)"
            )
        if not hmac.compare_digest(str(expected_checksum), actual_checksum):
            raise DraftChecksumError(
                f"checksum mismatch for {label}: expected {expected_checksum}, actual {actual_checksum}"
            )
        policy = (promotion_policy or self.promotion_policy).for_draft(draft)

        status = str(draft.get("status") or "pending")
        review = draft.get("review") or {}
        payload = draft.get("payload") or {}
        if not isinstance(payload, dict):
            raise ValueError("draft.payload must be a mapping")
        merged_into = review.get("merged_into") or payload.get("merged_into")

        if status == "merged":
            if not merged_into:
                raise ValueError(f"merged draft {label} has no merged_into target")
            return {
                "promoted": False,
                "already_promoted": False,
                "merged": True,
                "merged_into": str(merged_into),
                "draft_id": draft_id,
                "label": label,
                "episode_id": None,
                "review_id": None,
                "checksum": actual_checksum,
                "db_writes": 0,
            }

        if status != "approved":
            raise PermissionError(f"draft {label} is {status!r}; only approved drafts can be promoted")
        if review.get("status") != "approved":
            raise PermissionError(f"draft {label} has no approved review; review it first")

        title = str(payload.get("title") or "").strip()
        narrative_summary = str(payload.get("narrative_summary") or "").strip()
        subjective_thought = str(payload.get("subjective_thought") or "").strip()
        if not title or not narrative_summary:
            raise ValueError(f"draft {label} is missing its reviewed title/summary")

        message_ids = parse_message_ids(draft.get("message_ids"))
        if not message_ids:
            raise ValueError(f"draft {label} has no message_ids")
        provenance = payload.get("provenance") or []
        if not isinstance(provenance, list) or not provenance:
            raise ValueError(f"draft {label} has no provenance")
        provenance_ids = [str((item or {}).get("raw_event_id") or "") for item in provenance]
        if set(provenance_ids) != set(message_ids):
            raise ValueError(f"draft {label} provenance does not match message_ids")

        if emotion_factor is not None and not isinstance(emotion_factor, dict):
            raise ValueError("emotion_factor must be a mapping")
        safe_emotion = clean_json(emotion_factor) if emotion_factor else {}
        review_note = redact(str(note or review.get("note") or ""))
        review_reviewer = str(reviewer or review.get("reviewer") or self.actor)
        episode_id = policy.episode_id(draft_id)
        review_id = policy.review_id(draft_id)

        with self.store.transaction():
            existing_draft = self.store.get_episode_draft(draft_id)
            if existing_draft is not None and existing_draft.get("status") == "promoted":
                try:
                    stored_payload = json.loads(existing_draft.get("payload") or "{}")
                except json.JSONDecodeError as exc:
                    raise RuntimeError(f"corrupt episode_drafts payload for {draft_id}") from exc
                promotion = stored_payload.get("promotion") or {}
                if promotion.get("checksum") != actual_checksum:
                    raise DraftChecksumError(
                        f"draft {label} was already promoted with a different checksum"
                    )
                stored_episode_id = str(promotion.get("episode_id") or episode_id)
                if not self.store.episode_exists(stored_episode_id):
                    raise RuntimeError(
                        f"draft {label} says it was promoted, but Episode {stored_episode_id!r} is missing"
                    )
                return {
                    "promoted": False,
                    "already_promoted": True,
                    "merged": False,
                    "draft_id": draft_id,
                    "label": label,
                    "episode_id": stored_episode_id,
                    "review_id": promotion.get("review_id"),
                    "checksum": actual_checksum,
                    "db_writes": 0,
                }

            if self.store.episode_exists(episode_id):
                raise RuntimeError(f"Episode id {episode_id!r} already exists")

            owners = self.store.episode_owners_by_message_id()
            conflicts = {
                message_id: owners[message_id]
                for message_id in message_ids
                if owners.get(message_id)
            }
            if conflicts:
                raise ValueError(
                    f"draft {label} has messages already cited by Episodes: {conflicts}"
                )

            body_parts: list[str] = []
            media_refs: list[dict[str, Any]] = []
            for item in provenance:
                item = item or {}
                sender = str(item.get("sender_name") or item.get("sender") or "?")
                text = str(item.get("body") or "")
                if text:
                    body_parts.append(policy.transcript.format(sender=sender, text=text))
                for media in item.get("media") or []:
                    media_refs.append(media if isinstance(media, dict) else {"type": str(media)})
            body = redact("\n".join(body_parts) if body_parts else narrative_summary)

            reconciliation = payload.get("reconciliation_log")
            if isinstance(reconciliation, str):
                reconciliation_log = {"draft": redact(reconciliation)} if reconciliation else {}
            elif isinstance(reconciliation, dict):
                reconciliation_log = clean_json(reconciliation)
            else:
                reconciliation_log = {}

            meters_snapshot = Meters.from_dict(self.store.kv_get("meters")).as_dict()
            meters_snapshot["source"] = policy.meters_source
            if safe_emotion:
                meters_snapshot["emotion_factor"] = safe_emotion

            ep = Episode(
                id=episode_id,
                kind=policy.kind,
                owner=policy.owner,
                ts=iso(),
                source=policy.source,
                confidence=str(payload.get("confidence") or policy.confidence),
                title=redact(title),
                body=body,
                tags=policy.tags,
                block_id="",
                chat=str(draft.get("chat") or ""),
                started_at=str(draft.get("window_start") or ""),
                ended_at=str(draft.get("window_end") or ""),
                message_ids=tuple(message_ids),
                media_refs=tuple(media_refs),
                subjective_thought=redact(subjective_thought),
                meters_snapshot=meters_snapshot,
                reconciliation_log=reconciliation_log,
                narrative_summary=redact(narrative_summary),
                situation_class=policy.situation_class,
                start_msg_id=str((provenance[0] or {}).get("message_id") or ""),
                end_msg_id=str((provenance[-1] or {}).get("message_id") or ""),
                anchors=tuple(
                    cleaned
                    for item in parse_anchors(payload.get("anchors"))
                    for cleaned in (" ".join(redact(item).split()),)
                    if cleaned
                ),
            )
            if not self.store.insert_episode(ep):
                raise RuntimeError(f"Episode id collision for {episode_id}")
            if not self.store.insert_episode_review(
                review_id, episode_id, policy.review_decision, note=review_note, reviewer=review_reviewer
            ):
                raise RuntimeError(f"could not write review {review_id}")

            promotion = {
                "draft_id": draft_id,
                "label": label,
                "episode_id": episode_id,
                "review_id": review_id,
                "checksum": actual_checksum,
                "reviewer": review_reviewer,
                "promoted_at": iso(),
                "emotion_factor": safe_emotion,
                "policy": policy.as_dict(),
            }
            self.store.append_control(
                policy.control_actor,
                policy.control_action,
                f"promote {label}",
                {
                    "draft_id": draft_id,
                    "label": label,
                    "episode_id": episode_id,
                    "review_id": review_id,
                    "checksum": actual_checksum,
                    "reviewer": review_reviewer,
                    "emotion_factor": safe_emotion,
                },
            )
            self.store.write_episode_draft(
                draft_id=draft_id,
                chat=str(draft.get("chat") or ""),
                window_start=str(draft.get("window_start") or ""),
                window_end=str(draft.get("window_end") or ""),
                message_ids=message_ids,
                status="promoted",
                model=str(draft.get("model") or ""),
                payload={"promotion": promotion, "review": review, "payload": payload},
            )
            return {
                "promoted": True,
                "already_promoted": False,
                "merged": False,
                "draft_id": draft_id,
                "label": label,
                "episode_id": episode_id,
                "review_id": review_id,
                "checksum": actual_checksum,
                "emotion_factor": safe_emotion,
                "db_writes": 1,
            }

    @_memory_write
    def review_episode(
        self,
        episode_id: str,
        decision: str,
        *,
        note: str = "",
        reviewer: str | None = None,
    ) -> dict:
        allowed = {"approved", "provisional", "needs_revision", "rejected"}
        if decision not in allowed:
            raise ValueError(f"decision must be one of {sorted(allowed)}")
        if decision == "needs_revision" and not str(note or "").strip():
            raise ValueError("needs_revision requires a reason in note")
        if not self.store.episode_exists(episode_id):
            raise KeyError(f"unknown episode: {episode_id}")
        reviewer = reviewer or self.actor
        review_id = (
            f"rev_{now().strftime('%Y%m%d%H%M%S')}_"
            f"{digest(episode_id + decision + note + iso())[:6]}"
        )
        self.store.insert_episode_review(
            review_id, episode_id, decision, note=redact(note), reviewer=reviewer
        )
        self.store.append_control(
            reviewer, "review_episode", episode_id, {"review_id": review_id, "decision": decision}
        )
        if decision == "rejected":
            due_at = iso(now() + timedelta(days=FORGET_GRACE_DAYS))
            self.store.schedule_forget(
                episode_id, due_at, reason="review:rejected", review_id=review_id
            )
        else:
            self.store.cancel_forget(
                episode_id, reason=f"review:{decision}", review_id=review_id
            )
        return self.store.reviews_for_episode(episode_id)[-1]

    def backfill_rejected_forgets(self) -> int:
        scheduled = 0
        for review in self.store.rejected_reviews():
            episode_id = str(review.get("episode_id") or "")
            if not episode_id:
                continue
            latest = self.store.latest_forget_events([episode_id]).get(episode_id)
            if latest and latest.get("kind") in {"quarantined", "applied"}:
                continue
            try:
                created = datetime.fromisoformat(str(review.get("created_at") or ""))
            except ValueError:
                continue
            due_at = iso(created + timedelta(days=FORGET_GRACE_DAYS))
            self.store.schedule_forget(
                episode_id,
                due_at,
                reason="review:rejected",
                review_id=str(review.get("id") or ""),
            )
            scheduled += 1
        return scheduled

    def apply_due_forgets(self) -> int:
        return self.store.apply_due_forgets()

    def status(self) -> dict:
        state = self.store.kv_get("runtime_state", "running")
        pending = self.store.kv_get("bulk_request")
        meters = Meters.from_dict(self.store.kv_get("meters"))
        last = self.store.kv_get("stance_last")
        if last:
            snapshot = dict(last)
            if "mood" not in snapshot:
                snapshot["mood"] = "未觀察到"
                snapshot["one_line_reason"] = (
                    snapshot.get("one_line_reason", "") + "心情：未觀察到。"
                )
            bands = Bands(**snapshot)
        else:
            bands = distill(meters, is_group=False, addressed=True)
        return {
            "state": state,
            "stance": {**bands.as_dict(), "meters": meters.as_dict()},
            "bulk_approval": self.store.kv_get("bulk_approval", "none"),
            "bulk_request": pending,
            "watchdog_mode": self.store.kv_get("watchdog_mode", "approve"),
            "nightly": nightly(),
            "last_control": self.store.last_control(),
            "server_time": iso(),
        }

    def control(
        self,
        action: str,
        *,
        actor: str | None = None,
        reason: str = "",
        confirm: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict:
        action = (action or "").strip().lower()
        actor = actor or self.actor
        state = self.store.kv_get("runtime_state", "running")
        if action == "kill":
            if confirm != "KILL EPISODA":
                raise PermissionError('confirmation phrase must be "KILL EPISODA"')
            self._set_state("killed", actor, action, reason, payload)
            return self.status()
        if action == "resume":
            if confirm != "RESUME EPISODA":
                raise PermissionError('confirmation phrase must be "RESUME EPISODA"')
            self.store.kv_set("runtime_state", "running")
            self.store.append_control(actor, action, reason, payload or {})
            return self.status()
        if action == "pause":
            self._set_state("paused", actor, action, reason, payload)
            return self.status()
        if action == "approve_bulk":
            if self.store.kv_get("bulk_approval", "none") != "pending":
                raise PermissionError("no pending bulk-change request")
            req = self.store.kv_get("bulk_request", {})
            self.store.kv_set("bulk_approval", "approved")
            self.store.kv_set("bulk_request", {"request": req, "approved_at": iso(), "actor": actor})
            if state == "paused":
                self.store.kv_set("runtime_state", "running")
            self.store.append_control(actor, action, reason, {"request": req})
            return self.status()
        if action == "deny_bulk":
            if self.store.kv_get("bulk_approval", "none") != "pending":
                raise PermissionError("no pending bulk-change request")
            req = self.store.kv_get("bulk_request", {})
            self.store.kv_set("bulk_approval", "denied")
            self.store.kv_set("runtime_state", "paused")
            self.store.append_control(actor, action, reason, {"request": req})
            return self.status()
        if action == "set_watchdog_mode":
            mode = (payload or {}).get("mode", "auto")
            if mode not in ("approve", "auto"):
                raise PermissionError("watchdog mode must be approve or auto")
            self.store.kv_set("watchdog_mode", mode)
            self.store.append_control(actor, action, reason, {"mode": mode})
            return self.status()
        raise ValueError(f"unknown control action: {action!r}")

    def _set_state(
        self, state: str, actor: str, action: str, reason: str, payload: dict[str, Any] | None
    ) -> None:
        self.store.kv_set("runtime_state", state)
        self.store.append_control(actor, action, reason, payload or {})

    def request_bulk_approval(
        self, *, delta: int, window_seconds: int, count: int, actor: str = "watchdog"
    ) -> dict:
        if self.store.kv_get("bulk_approval", "none") == "pending":
            return self.status()
        mode = self.store.kv_get("watchdog_mode", "approve")
        if mode == "auto":
            self.store.append_control(actor, "bulk_auto", "watchdog in auto mode", {"delta": delta})
            return self.status()
        req = {
            "delta": delta,
            "count": count,
            "window_seconds": window_seconds,
            "requested_at": iso(),
            "reason": "episode volume changed sharply outside nightly consolidation",
        }
        self.store.kv_set("bulk_approval", "pending")
        self.store.kv_set("bulk_request", req)
        self.store.append_control(actor, "bulk_request", req["reason"], req)
        return self.status()

    def note_watchdog(self, *, count: int, delta: int, window_seconds: int) -> None:
        self.store.kv_set("watchdog_last_count", count)
        self.store.kv_set("watchdog_last_at", iso())
        self.store.kv_set("watchdog_last_delta", delta)
        self.store.kv_set("watchdog_window", window_seconds)
