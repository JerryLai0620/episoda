"""Unit tests for four-part Episode format gate and speaker attribution."""
from __future__ import annotations

import pytest

from episoda.attribution import attribution_problem, speaker_claims_problem, speaker_tags, transcript_speakers
from episoda.episode_format import EpisodeFormatError, render_body, require_episode

TRANSCRIPT = (
    "[2026-12-10T10:00:00Z] in Vera: 週末我想去試抹茶千層蛋糕\n"
    "[2026-12-10T10:01:00Z] in Dave: 我負責續約車險同洗車"
)


def test_four_part_format_gate() -> None:
    body = render_body(
        content="討論週末計畫",
        thread="家庭安排",
        understanding="分工明確",
        response="記低各自負責項目",
    )
    require_episode(
        body=body,
        kind="curated",
        narrative_summary="Vera 與 Dave 分工。",
        subjective_thought="條理清晰。",
    )
    with pytest.raises(EpisodeFormatError):
        require_episode(
            body="[2026-12-10T10:00:00Z] in Vera: hi\n[2026-12-10T10:01:00Z] out Episoda: hi",
            kind="conversation",
            narrative_summary="greeting",
            subjective_thought="none",
        )
    with pytest.raises(EpisodeFormatError):
        require_episode(body="missing headers", kind="curated", narrative_summary="x", subjective_thought="y")


def test_speaker_attribution_checks() -> None:
    assert transcript_speakers(TRANSCRIPT) == ["Vera", "Dave"]
    assert speaker_tags(TRANSCRIPT) == ("speaker:vera", "speaker:dave")

    # Omitting a participant fails attribution_problem
    assert "Dave" in attribution_problem("Vera 話想去食蛋糕。", TRANSCRIPT)
    assert attribution_problem("Vera 想試抹茶蛋糕，Dave 負責車險。", TRANSCRIPT) == ""

    # Swapped speaker claims fail speaker_claims_problem
    swapped = {
        "speakers": [
            {"name": "Vera", "said": "續約車險同洗車"},
            {"name": "Dave", "said": "試抹茶千層蛋糕"},
        ]
    }
    assert "Vera" in speaker_claims_problem(swapped, TRANSCRIPT)

    valid = {
        "speakers": [
            {"name": "Vera", "said": "想試抹茶千層蛋糕"},
            {"name": "Dave", "said": "負責續約車險"},
        ]
    }
    assert speaker_claims_problem(valid, TRANSCRIPT) == ""
