# Episoda

**English** | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md) | [Русский](README.ru.md)

**A governed, episode-native memory engine for AI agents and companions.**

Episoda stores subjective **Episodes**—not raw chat logs—inside an append-only SQLite ledger. Every memory write passes through a deterministic write gate and an orthogonal dual-axis Critic Gate, while retrieval combines parallel hybrid search with bounded read-time exponential decay and strict per-chat isolation.

---

## Core Design Principles

1. **Append-Only Auditability & Non-Destructive Lifecycle**
   - SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers enforce immutability on `episodes`, `claims`, `episode_reviews`, `episode_links`, and `episode_retractions`.
   - Mistakes or outdated facts are corrected via **`supersedes`** links and **`episode_retractions`**—excluded from recall and FTS5 immediately while remaining readable by ID for audit.
   - Rejected memories enter review-driven quarantine (`rejected` → 7-day grace window → `episode_tombstones` content-hash audit record).
2. **Orthogonal Dual-Axis Critic Gate (`episoda/critic.py`)**
   - **Axis 1 — Risk / Safety (`human` / `needs_revision`)**: `fact_conflict`, `attribution_conflict`, failed `attribution` or `safety` gates, protected kinds/topics (`soul`, `decision`, `owner_profile`, `policy`), and state-flip markers (`decision_flip`) always require human review regardless of confidence.
   - **Axis 2 — Value / Confidence (`drop` / `park` / `provisional` / `auto_approve`)**: Pure greetings, media-only chatter, and low-confidence `low_value` noise drop cleanly; uncertain routine items stay recallable as `provisional` (`× 0.85` governance weight); verified low-risk routines auto-approve (`auto:1`).
3. **Parallel Hybrid Recall with Bounded Read-Time Decay (`episoda/minimal/`)**
   - **Parallel Lanes**: Lexical matching (`situation_class` + CJK bigram / ASCII + synonym expansion) ∥ SQLite FTS5 BM25 ∥ Corpus-mean-centered cosine vectors (`384`-dim) ∥ 1-hop typed link expansion (`semantic`, `shared_tag`, `entity`, `supersedes`), fused via Reciprocal Rank Fusion (RRF).
   - **Read-Time Decay**: Unprotected Episodes decay purely at read time without mutating stored rows:
     $$w = \text{floor} + (1 - \text{floor}) \cdot 0.5^{\text{age\_days} / \text{half\_life\_days}}$$
     Default `half_life_days = 45.0` and `floor = 0.35`, ensuring old memories never vanish to zero while `protected` Episodes (`tags` containing `protected` or `kind` in `soul` / `decision` / `owner_profile` / `policy`) remain strictly `1.0`.
4. **Speaker Attribution & Cross-Chat Isolation**
   - Multi-speaker transcripts check speaker claims (`episoda/attribution.py`) to prevent conflating who said what in group chats.
   - Every recall query scopes strictly to `(chat = ? OR chat = '')`, preventing private DM memories from leaking into group conversations.

---

## System Architecture

```mermaid
flowchart TD
    In["Inbound Messages / Raw Events"] --> Block["Open Block (Gap / Topic-Shift Detection)"]
    Block --> Draft["Episode Draft (4-Part Format Gate)"]
    Draft --> Critic{"Dual-Axis Critic Gate"}

    Critic -->|"Axis 1: Conflict / Protected / Attribution Risk"| Human["Human Review (needs_revision)"]
    Critic -->|"Axis 2: Greeting / Noise"| Drop["Drop / Park (No Episode)"]
    Critic -->|"Axis 2: Uncertain Routine"| Prov["Provisional (gov_weight = 0.85)"]
    Critic -->|"Axis 2: Safe Routine >= 0.78"| Auto["Auto-Approve (auto:1)"]

    Human -->|"Approved"| Ledger[("Append-Only SQLite Ledger\nepisodes + episodes_fts")]
    Prov --> Ledger
    Auto --> Ledger

    Human -->|"Rejected"| Quarantine["Quarantine -> 7d Grace -> Tombstone"]
    Ledger -->|"Corrected"| Supersede["Supersede + Retract (Auditable by ID)"]

    Query["Recall Query (chat-scoped)"] --> Lanes["Parallel Lanes:\nLexical || FTS5 || Centered Vector || 1-Hop Links"]
    Ledger -->|"Read Gate (NOT_RETRACTED & NOT_FORGOTTEN)"| Lanes
    Lanes --> RRF["RRF Fusion * Governance Weight"]
    RRF --> Decay{"Read-Time Decay\nprotected -> 1.0\nnormal -> [0.35, 1.0]"}
    Decay --> Evidence["Ranked Evidence"]
```

---

## Quickstart

**Prerequisites**: Python 3.10+ with zero external core dependencies (stdlib + SQLite FTS5 only).
Run commands directly from the repository root (`python3 -m episoda ...`), or optionally install editable with `pip install -e .`.

### 1. Run Offline Examples (Zero API Key)

Episoda ships with four self-contained offline examples in [`examples/`](examples/README.md):

```bash
python3 examples/01_governed_retraction.py
python3 examples/02_decay_and_protection.py
python3 examples/03_group_vera_chuck_dave.py
python3 examples/04_minimal_companion.py
```

### 2. CLI Workspace Initialization

Initialize a local `.episoda/` workspace with language preferences and communication boundaries stored as a `protected` Episode:

```bash
python3 -m episoda init \
  --dir .episoda \
  --lang zh-TW \
  --persona-rules "使用國語交流；直接坦誠、不保留、不討好迎合" \
  --json

python3 -m episoda status --dir .episoda
python3 -m episoda recall "語言偏好 溝通風格" --dir .episoda
```

### 3. One-Prompt Setup for Coding Agents (OpenCode / Claude Code)

This repository includes [`AGENTS.md`](AGENTS.md) and [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md) (mirrored in [`.opencode/skills/episoda-setup/SKILL.md`](.opencode/skills/episoda-setup/SKILL.md)). Paste a single instruction into OpenCode or Claude Code:

```text
請你配置 episoda，並用國語跟我交流，過程中不需要有任何保留或者討好。
```

The agent will automatically initialize `.episoda/memory.db`, persist your language and anti-sycophancy rules as a `protected` Episode (`decay = 1.0`), verify recall readback, and immediately adopt those boundaries.

### 4. Minimal Python API

```python
from episoda import Stance, Store, hybrid_recall, render_body

store = Store(":memory:")
stance = Stance(store, actor="owner")

ep = stance.remember(
    title="Architecture Decision: SQLite FTS5",
    body=render_body(
        content="Use SQLite FTS5 with CJK bigram segmentation.",
        thread="Storage selection",
        understanding="Single-file local persistence keeps memory self-contained.",
        response="Enabled FTS5 alongside append-only triggers.",
    ),
    kind="curated",
    chat="project-core",
    tags=("architecture", "protected"),
    anchors=("SQLite", "FTS5", "architecture"),
    narrative_summary="Selected SQLite FTS5 for local hybrid recall.",
    subjective_thought="Zero external DB dependencies keeps setup reliable.",
    situation_class="工作",  # canonical situation class ("work")
)
stance.review_episode(ep.id, "approved", note="Confirmed", reviewer="owner")

hits = hybrid_recall(store, "SQLite FTS5", chat="project-core")
print([h.title for h in hits])
```

---

## Repository Layout

| Path | Description |
| --- | --- |
| `episoda/` | Core engine (`store.py`, `stance.py`, `critic.py`, `attribution.py`, `episode_format.py`, `links.py`, `vectors.py`, `workspace.py`, `cli.py`) |
| `episoda/minimal/` | Pure recall & bounded read-time decay (`recall.py`, `hybrid.py`, `gate.py`, `loop.py`, `express.py`) |
| `examples/` | 4 zero-key offline demonstrations ([`examples/README.md`](examples/README.md)) |
| `skills/episoda-setup/` | Standard coding-agent configuration skill (`SKILL.md`) |
| `.opencode/skills/episoda-setup/` | OpenCode-compatible skill mirror |
| `scripts/check_no_pii.py` | Repository PII and private-identifier scanner |
| `tests/` | Unit tests and example subprocess smoke suite |

## Running Tests & PII Scan

```bash
python3 -m pytest -q
python3 scripts/check_no_pii.py
```

## License

MIT — see [LICENSE](LICENSE).
