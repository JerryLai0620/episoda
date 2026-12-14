"""Command-line interface for Episoda workspace setup and memory operations."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .minimal.hybrid import hybrid_recall
from .stance import Stance
from .store import Store
from .workspace import DEFAULT_WORKSPACE_DIR, init_workspace


def _print_json(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _resolve_db(workspace_dir: str) -> Path:
    root = Path(workspace_dir)
    cfg_path = root / "config.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            raw = str((cfg.get("memory") or {}).get("db") or "").strip()
            if raw:
                candidate = Path(raw)
                return candidate if candidate.is_absolute() else root / candidate
        except (OSError, ValueError):
            pass
    return root / "memory.db"


def _prompt_interactive(args: argparse.Namespace) -> tuple[str, list[str], str, str]:
    lang = input(f"Primary language [{args.lang}]: ").strip() or args.lang
    owner = input(f"Owner name [{args.owner}]: ").strip() or args.owner
    agent_name = input(f"Agent name [{args.agent_name}]: ").strip() or args.agent_name
    raw_rules = input("Communication boundary rules (semicolon-separated, optional): ").strip()
    rules = [raw_rules] if raw_rules else list(args.rule or [])
    return lang, rules, owner, agent_name


def cmd_init(args: argparse.Namespace) -> int:
    rules: list[str] = []
    if args.persona_rules:
        rules.append(args.persona_rules)
    if args.rule:
        rules.extend(args.rule)
    lang = args.lang
    owner = args.owner
    agent_name = args.agent_name
    if args.interactive and sys.stdin.isatty():
        lang, rules, owner, agent_name = _prompt_interactive(args)

    result = init_workspace(
        args.dir,
        lang=lang,
        persona_rules=rules or None,
        owner=owner,
        agent_name=agent_name,
    )
    if args.json:
        _print_json(result)
    else:
        print(f"Initialized episoda workspace at {result['workspace']}")
        print(f"- language: {result['language']}")
        print(f"- protected episode: {result['protected_episode_id']} (decay={result['verified']['protected_decay_weight']})")
        if result["bootstrap_episode_id"]:
            print(f"- bootstrap episode: {result['bootstrap_episode_id']}")
        print(f"- recall check: {result['verified']['recall_hits']} hit(s)")
    return 0


def cmd_remember(args: argparse.Namespace) -> int:
    db_path = _resolve_db(args.dir)
    if not db_path.exists():
        raise FileNotFoundError(f"memory.db not found in {args.dir}; run 'python3 -m episoda init' first")
    tags = tuple(t.strip() for t in (args.tags or "").split(",") if t.strip())
    if args.protected and "protected" not in tags:
        tags = tags + ("protected",)
    anchors = tuple(a.strip() for a in (args.anchors or "").split(",") if a.strip())

    store = Store(db_path)
    stance = Stance(store, actor=args.actor)
    try:
        ep = stance.remember(
            title=args.title,
            body=args.body,
            kind=args.kind,
            chat=args.chat,
            tags=tags,
            anchors=anchors,
            supersedes=args.supersedes,
            narrative_summary=args.summary or args.title,
            subjective_thought=args.thought or "CLI recorded memory.",
            situation_class=args.situation,
            validate=args.validate,
        )
        stance.review_episode(
            ep.id,
            args.review,
            note=args.review_note or "CLI remember",
            reviewer=args.actor,
        )
        out = {"ok": True, "episode_id": ep.id, "title": ep.title, "kind": ep.kind, "review": args.review}
    finally:
        store.close()

    if args.json:
        _print_json(out)
    else:
        print(f"Stored [{ep.id}] {ep.title} (review={args.review})")
    return 0


def cmd_recall(args: argparse.Namespace) -> int:
    db_path = _resolve_db(args.dir)
    if not db_path.exists():
        raise FileNotFoundError(f"memory.db not found in {args.dir}; run 'python3 -m episoda init' first")
    store = Store(db_path)
    try:
        hits = hybrid_recall(
            store,
            args.query,
            chat=args.chat,
            limit=args.limit,
            include_unapproved=args.include_unapproved,
        )
        items = [
            {
                "episode_id": h.episode_id,
                "title": h.title,
                "kind": h.kind,
                "score": h.score,
                "fused": h.fused,
                "review_status": h.review_status,
                "tags": list(h.tags),
                "narrative": h.narrative,
            }
            for h in hits
        ]
    finally:
        store.close()

    if args.json:
        _print_json({"ok": True, "query": args.query, "count": len(items), "hits": items})
    else:
        if not items:
            print("No matching episodes.")
        for item in items:
            print(f"- [{item['episode_id']}] {item['title']} (score={item['score']}, fused={item['fused']})")
            print(f"  {item['narrative'][:160]}")
    return 0


def cmd_retract(args: argparse.Namespace) -> int:
    db_path = _resolve_db(args.dir)
    if not db_path.exists():
        raise FileNotFoundError(f"memory.db not found in {args.dir}")
    store = Store(db_path)
    stance = Stance(store, actor=args.actor)
    try:
        ok = stance.retract_episode(args.episode_id, args.reason, actor=args.actor)
    finally:
        store.close()
    out = {"ok": ok, "episode_id": args.episode_id, "reason": args.reason}
    if args.json:
        _print_json(out)
    else:
        print(f"Retracted {args.episode_id}: {ok}")
    return 0 if ok else 1


def cmd_status(args: argparse.Namespace) -> int:
    root = Path(args.dir)
    db_path = _resolve_db(args.dir)
    cfg_path = root / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    if not db_path.exists():
        out = {"ok": False, "workspace": str(root), "error": "memory.db not initialized"}
        if args.json:
            _print_json(out)
        else:
            print(out["error"])
        return 1
    store = Store(db_path)
    try:
        metrics = store.metrics()
        profiles = store.list_episodes(limit=5, kind="owner_profile")
    finally:
        store.close()
    out = {
        "ok": True,
        "workspace": str(root),
        "db_path": str(db_path),
        "language": cfg.get("language", ""),
        "persona_rules": cfg.get("persona_rules", []),
        "metrics": metrics,
        "protected_profiles": [
            {"id": p["id"], "title": p["title"], "tags": p["tags"]} for p in profiles
        ],
    }
    if args.json:
        _print_json(out)
    else:
        print(f"Workspace: {out['workspace']} (language={out['language']})")
        print(f"Episodes: {metrics['episodes']} (retracted={metrics['retracted']})")
        for p in out["protected_profiles"]:
            print(f"- profile [{p['id']}] {p['title']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="episoda",
        description="Governed episode-native memory CLI.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="Initialize .episoda workspace and protected boundary memory")
    p.add_argument("--dir", default=DEFAULT_WORKSPACE_DIR, help="Workspace directory (default: .episoda)")
    p.add_argument("--lang", default="en", help="Primary communication language (e.g. zh-TW, zh, en)")
    p.add_argument("--persona-rules", default="", help="Semicolon-separated communication/boundary rules")
    p.add_argument("--rule", action="append", default=[], help="Add one boundary rule (repeatable)")
    p.add_argument("--owner", default="owner", help="Owner identifier")
    p.add_argument("--agent-name", default="Episoda", help="Agent display name")
    p.add_argument("-i", "--interactive", action="store_true", help="Prompt interactively for options")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("remember", help="Record an Episode through the Stance write gate")
    p.add_argument("--dir", default=DEFAULT_WORKSPACE_DIR)
    p.add_argument("--title", required=True)
    p.add_argument("--body", required=True)
    p.add_argument("--kind", default="note")
    p.add_argument("--chat", default="")
    p.add_argument("--tags", default="")
    p.add_argument("--anchors", default="")
    p.add_argument("--protected", action="store_true")
    p.add_argument("--supersedes", default="")
    p.add_argument("--summary", default="")
    p.add_argument("--thought", default="")
    p.add_argument("--situation", default="")
    p.add_argument("--validate", action="store_true", default=False)
    p.add_argument("--review", default="approved", choices=["approved", "provisional", "needs_revision"])
    p.add_argument("--review-note", default="")
    p.add_argument("--actor", default="owner")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_remember)

    p = sub.add_parser("recall", help="Recall Episodes using hybrid FTS5 + decay ranking")
    p.add_argument("query")
    p.add_argument("--dir", default=DEFAULT_WORKSPACE_DIR)
    p.add_argument("--chat", default="")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--include-unapproved", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_recall)

    p = sub.add_parser("retract", help="Retract an Episode from recall while preserving audit row")
    p.add_argument("episode_id")
    p.add_argument("--reason", required=True)
    p.add_argument("--dir", default=DEFAULT_WORKSPACE_DIR)
    p.add_argument("--actor", default="owner")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_retract)

    p = sub.add_parser("status", help="Inspect workspace configuration and memory counts")
    p.add_argument("--dir", default=DEFAULT_WORKSPACE_DIR)
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2
