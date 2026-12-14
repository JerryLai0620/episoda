# Episoda Agent Instructions

This repository provides `episoda`, a governed episode-native memory engine.

## Configuring Episoda for a User

When the user asks you to configure or initialize `episoda` (for example: setting a communication language or rules like directness and anti-sycophancy):

1. Read and follow [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md).
2. Run:
   ```bash
   python3 -m episoda init --dir .episoda --lang "<lang>" --persona-rules "<rules>" --json
   ```
3. Verify with:
   ```bash
   python3 -m episoda status --dir .episoda --json
   python3 -m episoda recall "<keywords matching the user's language/rules>" --dir .episoda --json
   ```
4. Immediately adopt the user's configured language and communication rules in your reply.

## Ongoing Memory Usage

- **Routine schedules / daily notes** (decay naturally toward `0.35` at read time): store directly via `python3 -m episoda remember --dir .episoda --title "..." --body "..." --anchors "..."`.
- **Long-term allergies, safety boundaries, or core principles** (must stay exempt from decay at `1.0`): ALWAYS pass `--protected` (or include `protected` in `--tags`, e.g. `--protected --tags "safety,boundaries"`).
- Retrieve context via `python3 -m episoda recall "<query>" --dir .episoda`.
- Never mutate SQLite `episodes` rows directly; use `python3 -m episoda retract <id> --reason "..."` to withdraw outdated memories.
