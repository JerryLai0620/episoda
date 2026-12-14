---
name: episoda-setup
description: Initialize a governed Episoda (.episoda/memory.db) project workspace, store protected user language and communication boundaries (such as anti-sycophancy), and verify read/write recall.
---

# Episoda Workspace Setup Skill

Use this skill whenever the user asks to configure, initialize, or personalize `episoda` for a project (including requests about communication language, honesty, directness, or anti-sycophancy boundaries).

## Procedure

1. **Extract User Preferences**:
   - Identify the requested primary language (`--lang`), e.g. `zh-TW` / `zh` for Mandarin (國語/中文) or `en` for English.
   - Identify all communication style and persona boundaries (`--persona-rules`), e.g. `"使用國語交流；直接坦誠、不保留、不討好迎合"` when the user asks for Mandarin without flattery or holding back.

2. **Initialize `.episoda/` Workspace**:
   Run the non-interactive CLI command from the repository root:
   ```bash
   python3 -m episoda init \
     --dir .episoda \
     --lang "<lang>" \
     --persona-rules "<rules>" \
     --json
   ```
   This single command automatically:
   - Creates `.episoda/config.json` and `.episoda/memory.db` (SQLite + FTS5 + append-only triggers).
   - Writes a `protected` (`kind="owner_profile"`, `tags="protected,config,persona,preferences,boundaries"`) Episode storing the language preference and anti-sycophancy boundaries so it is exempt from read-time decay (`decay = 1.0`).
   - Writes and approves the initial verified bootstrap Episode (`Episoda Workspace Initialized`).
   - Runs a readback verification via `hybrid_recall` and `read_time_decay`.

3. **Verify Workspace Status & Recall**:
   Confirm both commands succeed:
   ```bash
   python3 -m episoda status --dir .episoda --json
   python3 -m episoda recall "語言偏好 溝通風格" --dir .episoda --json
   ```

4. **Record Optional Additional Memories & Respond**:
   - Use `python3 -m episoda remember --dir .episoda --title "..." --body "..." --anchors "..."` to save any extra project context the user shared.
   - Respond to the user in the **exact requested language and tone** (e.g., direct Mandarin with zero flattery), reporting the initialized `.episoda/` paths, stored protected Episode ID, and recall check result.
