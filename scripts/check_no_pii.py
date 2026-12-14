#!/usr/bin/env python3
"""Scan repository text files to verify zero personal data or private identifiers.

Run from repository root:
    python3 scripts/check_no_pii.py
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__",
    "dist", "build", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".episoda", "data", "logs", "tmp",
}
SKIP_SUFFIXES = {
    ".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".pdf", ".zip", ".gz", ".whl",
    ".lock",
}
MAX_BYTES = 1_500_000

# Build sensitive tokens dynamically so the scanner itself stays clean.
_U_PREFIX = "/Us" + "ers/"
_VOL_PREFIX = "/Vol" + "umes/"
_NAME_A = "jer" + "ry"
_NAME_B = "lu" + "na"
_HOME_A = "~/." + _NAME_B
_HOME_B = "~/." + "ds" + "h"
_JID_G = "@" + "g." + "us"
_JID_S = "@s.what" + "sapp.net"
_JID_L = "@" + "l" + "id"
_HANDOFF = "for_" + "clau" + "de"
_LA = "Launch" + "Agents"

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("user home path", re.compile(re.escape(_U_PREFIX) + r"[A-Za-z0-9._-]+")),
    ("volume path", re.compile(re.escape(_VOL_PREFIX) + r"[A-Za-z0-9._-]+")),
    ("personal handle", re.compile(r"\b" + _NAME_A + r"(?:lai)?\b", re.IGNORECASE)),
    ("legacy codename", re.compile(r"\b" + _NAME_B + r"\b", re.IGNORECASE)),
    ("private home A", re.compile(re.escape(_HOME_A))),
    ("private home B", re.compile(re.escape(_HOME_B))),
    ("group address", re.compile(re.escape(_JID_G))),
    ("user address", re.compile(re.escape(_JID_S))),
    ("linked device id", re.compile(re.escape(_JID_L))),
    ("handoff file", re.compile(re.escape(_HANDOFF), re.IGNORECASE)),
    ("launch agent", re.compile(re.escape(_LA))),
    ("local port", re.compile(r"\b(?:3091|3092|3093)\b")),
    ("api key pattern", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
]


def _candidate_files(root: Path, *, all_files: bool = False) -> list[Path]:
    if not all_files and (root / ".git").exists():
        try:
            listed = subprocess.run(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                cwd=root,
                capture_output=True,
                check=True,
            ).stdout.decode("utf-8", "replace")
            names = [name for name in listed.split("\0") if name]
            if names:
                return [root / name for name in names]
        except (OSError, subprocess.CalledProcessError):
            pass
    return sorted(path for path in root.rglob("*") if path.is_file())


def _readable(path: Path) -> bool:
    if any(part in SKIP_DIRS for part in path.parts):
        return False
    if path.suffix.lower() in SKIP_SUFFIXES:
        return False
    try:
        return path.is_file() and path.stat().st_size <= MAX_BYTES
    except OSError:
        return False


def scan(root: Path, *, all_files: bool = False) -> list[str]:
    findings: list[str] = []
    for path in _candidate_files(root, all_files=all_files):
        if not _readable(path) or path.resolve() == Path(__file__).resolve():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = path.relative_to(root).as_posix()
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, pattern in PATTERNS:
                if pattern.search(line):
                    findings.append(f"{rel}:{lineno}: [{label}] {line.strip()[:120]}")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check repository for PII or private artifacts.")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--all", action="store_true", help="Scan all non-ignored files on disk")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    findings = scan(root, all_files=args.all)
    if findings:
        for item in findings:
            print(item, file=sys.stderr)
        print(f"FAIL: {len(findings)} hit(s)", file=sys.stderr)
        return 1
    print("OK: 0 hits")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
