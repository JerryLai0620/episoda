"""Subprocess smoke tests ensuring all offline examples execute cleanly."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

EXAMPLES = [
    (
        "examples/01_governed_retraction.py",
        ["[1] Critic=auto_approve", "[3] Post-retraction recall:", "[5] Append-only guard blocked mutation:"],
    ),
    (
        "examples/02_decay_and_protection.py",
        ["ep_90d_protected", "ep_1000d_routine", "Verified: protected=1.0000"],
    ),
    (
        "examples/03_group_vera_chuck_dave.py",
        ["[1] Caught misattribution:", "[2] family-group attribution recall:", "family-group secret hits=0"],
    ),
    (
        "examples/04_minimal_companion.py",
        ["--- Turn 1 ---", "--- Turn 2 ---", "Minimal 2-turn loop completed cleanly."],
    ),
]


@pytest.mark.parametrize("rel_path,expected_tokens", EXAMPLES)
def test_example_runs_offline(rel_path: str, expected_tokens: list[str]) -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / rel_path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"{rel_path} failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    for token in expected_tokens:
        assert token in proc.stdout, f"Missing {token!r} in stdout of {rel_path}:\n{proc.stdout}"
