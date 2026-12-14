"""Unit tests for workspace initialization and CLI subcommands."""
from __future__ import annotations

import json
from pathlib import Path

from episoda.cli import main
from episoda.minimal.recall import read_time_decay
from episoda.store import Store
from episoda.workspace import init_workspace


def test_init_workspace_creates_protected_profile_and_verifies_recall(tmp_path: Path) -> None:
    ws = tmp_path / ".episoda"
    res = init_workspace(
        ws,
        lang="zh-TW",
        persona_rules="使用國語交流；直接坦誠、不保留、不討好迎合",
        owner="owner",
    )
    assert res["ok"] is True
    assert (ws / "config.json").is_file()
    assert (ws / "memory.db").is_file()
    assert res["verified"]["protected_decay_weight"] == 1.0
    assert res["verified"]["recall_hits"] >= 1

    cfg = json.loads((ws / "config.json").read_text(encoding="utf-8"))
    assert cfg["language"] == "zh-TW"
    assert len(cfg["persona_rules"]) == 2

    store = Store(ws / "memory.db")
    try:
        profile = store.get_episode(res["protected_episode_id"])
        assert profile is not None
        assert "使用國語交流" in profile["body"]
        assert read_time_decay(profile) == 1.0
    finally:
        store.close()


def test_cli_init_remember_recall_retract_status(tmp_path: Path, capsys) -> None:
    ws = tmp_path / ".episoda"
    rc = main([
        "init", "--dir", str(ws), "--lang", "zh-TW",
        "--persona-rules", "直接坦誠，不討好", "--json",
    ])
    assert rc == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["ok"] is True

    assert main([
        "remember", "--dir", str(ws),
        "--title", "Database Engine",
        "--body", "Project uses SQLite FTS5 for deterministic recall.",
        "--anchors", "SQLite,FTS5",
        "--json",
    ]) == 0
    rem_out = json.loads(capsys.readouterr().out)
    ep_id = rem_out["episode_id"]

    assert main(["recall", "SQLite FTS5", "--dir", str(ws), "--json"]) == 0
    rec_out = json.loads(capsys.readouterr().out)
    assert any(h["episode_id"] == ep_id for h in rec_out["hits"])

    assert main(["retract", ep_id, "--reason", "outdated", "--dir", str(ws), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True

    assert main(["recall", "SQLite FTS5", "--dir", str(ws), "--json"]) == 0
    rec_after = json.loads(capsys.readouterr().out)
    assert all(h["episode_id"] != ep_id for h in rec_after["hits"])

    assert main(["status", "--dir", str(ws), "--json"]) == 0
    st_out = json.loads(capsys.readouterr().out)
    assert st_out["metrics"]["retracted"] == 1
