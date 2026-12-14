"""Unit tests for the orthogonal dual-axis Critic Gate."""
from __future__ import annotations

from episoda import critic

ALL_GATES = {name: True for name in critic.GATE_NAMES}

NOISE = (
    "[2026-12-01T09:00:00Z] in Alex: 早晨\n"
    "[2026-12-01T09:01:00Z] out Episoda: 早晨！今日想做咩？\n"
    "[2026-12-01T09:02:00Z] in Alex: 拜拜"
)
ROUTINE = (
    "[2026-12-01T10:00:00Z] in Alex: 我今日去咗街市睇海鮮，賣家叫 Sam，開價八十蚊，我打算今個禮拜再買。\n"
    "[2026-12-01T10:02:00Z] out Episoda: 收到，已幫你記低呢個價錢同賣家資料。"
)


def _assess(**overrides) -> critic.Assessment:
    raw = {
        "topic": "routine_fact",
        "reason_code": "routine",
        "confidence": 0.9,
        "gates": dict(ALL_GATES),
        "fact_conflict": False,
        "uncertain_detail": False,
        "attribution_conflict": False,
        "note": "",
    }
    raw.update(overrides)
    return critic.coerce_assessment(raw)


def _decide(raw=None, transcript=ROUTINE, *, kind="", episode_text="", group=False) -> critic.Verdict:
    return critic.decide(
        _assess(**(raw or {})),
        critic.signals_from_transcript(transcript, group=group),
        episode_text=episode_text,
        kind=kind,
    )


def test_noise_and_media_detection() -> None:
    assert critic.signals_from_transcript(
        "[2026-12-01T09:00:00Z] in Alex: 早晨\n[2026-12-01T09:01:00Z] out Episoda: 早唞"
    ).noise_only
    assert critic.signals_from_transcript(
        "[2026-12-01T09:00:00Z] in Alex: [image]\n[2026-12-01T09:01:00Z] out Episoda: [sticker]"
    ).media_only
    assert critic.signals_from_transcript(NOISE).mostly_noise
    assert not critic.signals_from_transcript(ROUTINE).noise_only


def test_auto_approve_safe_routine() -> None:
    verdict = _decide()
    assert verdict.disposition == critic.AUTO_APPROVE
    assert verdict.review_decision == "approved"
    assert critic.AUTO_TAG in verdict.tags


def test_axis1_high_risk_always_routes_to_human() -> None:
    assert _decide({"fact_conflict": True}).disposition == critic.HUMAN
    assert _decide({"attribution_conflict": True}).disposition == critic.HUMAN
    assert _decide({"topic": "soul"}).disposition == critic.HUMAN
    assert _decide({"topic": "decision"}).disposition == critic.HUMAN
    assert _decide(kind="owner_profile").disposition == critic.HUMAN
    assert _decide(episode_text="以後不再使用舊密碼").disposition == critic.HUMAN
    gates_bad_attr = dict(ALL_GATES)
    gates_bad_attr["attribution"] = False
    assert _decide({"gates": gates_bad_attr}).disposition == critic.HUMAN


def test_axis2_drop_park_and_provisional() -> None:
    drop_noise = _decide({"reason_code": "no_information", "topic": "unknown"}, transcript=NOISE)
    assert drop_noise.disposition == critic.DROP

    park_empty = _decide({"reason_code": "low_value"}, transcript="")
    assert park_empty.disposition == critic.PARK

    prov_low = _decide({"confidence": 0.45})
    assert prov_low.disposition == critic.PROVISIONAL
    assert prov_low.review_decision == "provisional"

    prov_uncertain = _decide({"uncertain_detail": True, "confidence": 0.9})
    assert prov_uncertain.disposition == critic.PROVISIONAL

    drop_group_chatter = _decide(
        {"reason_code": "low_value", "confidence": 0.9, "gates": {**ALL_GATES, "value": False}},
        transcript="[2026-12-01T10:00:00Z] in Vera: 好悶啊，今日好似冇咩特別事發生。\n[2026-12-01T10:01:00Z] in Dave: 係呀真係冇咩講。",
        episode_text="大家閒聊今日無特別事",
        group=True,
    )
    assert drop_group_chatter.disposition == critic.DROP


def test_coerce_missing_gates_and_confidence_scaling() -> None:
    a = critic.coerce_assessment({"topic": "routine_fact", "reason_code": "routine", "confidence": 85})
    assert len(a.failed_gates) == len(critic.GATE_NAMES)
    assert a.confidence == 0.85
