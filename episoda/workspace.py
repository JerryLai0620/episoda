"""Workspace initialization and read/write verification for CLI coding agents."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .config import iso
from .episode_format import render_body
from .minimal.hybrid import hybrid_recall
from .minimal.recall import DECAY_FLOOR, DECAY_HALF_LIFE_DAYS, read_time_decay
from .stance import Stance
from .store import Store

DEFAULT_WORKSPACE_DIR = ".episoda"


def _normalise_rules(persona_rules: str | Iterable[str] | None) -> list[str]:
    if persona_rules is None:
        return []
    if isinstance(persona_rules, str):
        raw_parts = [part.strip() for part in persona_rules.replace("；", "\n").replace(";", "\n").splitlines()]
        return [p for p in raw_parts if p]
    out: list[str] = []
    for item in persona_rules:
        clean = str(item or "").strip()
        if clean and clean not in out:
            out.append(clean)
    return out


def init_workspace(
    workspace_dir: Path | str = DEFAULT_WORKSPACE_DIR,
    *,
    lang: str = "en",
    persona_rules: str | Iterable[str] | None = None,
    owner: str = "owner",
    agent_name: str = "Episoda",
) -> dict:
    """Initialize ``workspace_dir`` with config, SQLite ledger, protected rules, and bootstrap memory."""
    root = Path(workspace_dir)
    root.mkdir(parents=True, exist_ok=True)
    db_path = root / "memory.db"
    config_path = root / "config.json"

    rules = _normalise_rules(persona_rules)
    if not rules:
        rules = ["Be direct, factual, and honest without flattery or sycophancy."]

    config = {
        "agent_name": str(agent_name or "Episoda").strip(),
        "owner": str(owner or "owner").strip(),
        "language": str(lang or "en").strip(),
        "persona_rules": rules,
        "memory": {
            "db": "memory.db",
            "decay_half_life_days": DECAY_HALF_LIFE_DAYS,
            "decay_floor": DECAY_FLOOR,
        },
        "updated_at": iso(),
    }
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    store = Store(db_path)
    stance = Stance(store, actor=config["owner"])
    try:
        existing_profiles = store.list_episodes(limit=5, kind="owner_profile")
        supersede_id = str(existing_profiles[0]["id"]) if existing_profiles else ""

        rules_block = "\n".join(f"- {r}" for r in rules)
        profile_body = (
            f"Primary Language: {config['language']}\n"
            f"Agent Name: {config['agent_name']}\n"
            f"Communication Boundaries:\n{rules_block}"
        )
        profile_ep = stance.remember(
            title="Language & Communication Boundaries",
            body=profile_body,
            kind="owner_profile",
            source="workspace-init",
            confidence="confirmed",
            tags=("protected", "config", "persona", "preferences", "boundaries"),
            anchors=(
                "language",
                "persona",
                "boundaries",
                "anti-sycophancy",
                "語言偏好",
                "溝通風格",
                "反迎合",
                config["language"],
            ),
            owner=config["owner"],
            actor=config["owner"],
            id_prefix="ep_profile",
            supersedes=supersede_id,
            narrative_summary=f"Language={config['language']}; rules={'; '.join(rules)}",
            subjective_thought="User communication preferences and anti-sycophancy boundary recorded as protected.",
            situation_class="邊界",
            validate=False,
        )
        stance.review_episode(
            profile_ep.id,
            "approved",
            note="Initial protected language and communication rules",
            reviewer=config["owner"],
        )

        bootstrap_ep = None
        if not store.list_episodes(limit=1, kind="curated"):
            boot_body = render_body(
                content=f"Initialized Episoda workspace at {root.name}/memory.db with language={config['language']}.",
                thread="Workspace bootstrap and configuration",
                understanding="The project memory ledger is active and governed by append-only rules and protected preferences.",
                response="Confirmed workspace health and verified recall readback.",
            )
            bootstrap_ep = stance.remember(
                title="Episoda Workspace Initialized",
                body=boot_body,
                kind="curated",
                source="workspace-init",
                confidence="confirmed",
                tags=("bootstrap", "verified"),
                anchors=("bootstrap", "episoda", "init", "初始化", "驗證"),
                owner=config["owner"],
                actor=config["owner"],
                id_prefix="ep_boot",
                narrative_summary=f"Workspace initialized for {config['language']} with {len(rules)} boundary rule(s).",
                subjective_thought="First verified memory stored after workspace initialization.",
                situation_class="工作",
                validate=True,
            )
            stance.review_episode(
                bootstrap_ep.id,
                "approved",
                note="Workspace bootstrap verification episode",
                reviewer=config["owner"],
            )

        hits = hybrid_recall(
            store,
            f"language persona boundaries 溝通風格 {config['language']}",
            limit=5,
        )
        profile_row = store.get_episode(profile_ep.id) or {}
        decay_weight = read_time_decay(profile_row)
        metrics = store.metrics()
    finally:
        store.close()

    return {
        "ok": True,
        "workspace": str(root),
        "config_path": str(config_path),
        "db_path": str(db_path),
        "language": config["language"],
        "persona_rules": rules,
        "protected_episode_id": profile_ep.id,
        "bootstrap_episode_id": bootstrap_ep.id if bootstrap_ep else None,
        "verified": {
            "recall_hits": len(hits),
            "recalled_ids": [h.episode_id for h in hits],
            "protected_decay_weight": decay_weight,
            "total_episodes": metrics["episodes"],
        },
    }
