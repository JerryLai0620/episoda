# Episoda Examples

**English** | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md) | [Русский](README.ru.md)

All examples run completely offline with zero external API keys, using `:memory:` or auto-cleaned temporary SQLite databases.

| Example | Demonstrates | Command |
| --- | --- | --- |
| [01_governed_retraction.py](01_governed_retraction.py) | Dual-axis Critic Gate, `supersedes`, non-destructive `retract_episode`, and append-only triggers | `python3 examples/01_governed_retraction.py` |
| [02_decay_and_protection.py](02_decay_and_protection.py) | Bounded read-time exponential decay (`floor=0.35`, `half_life=45d`) vs `protected` (`1.0`) | `python3 examples/02_decay_and_protection.py` |
| [03_group_vera_chuck_dave.py](03_group_vera_chuck_dave.py) | Multi-speaker attribution checks (Vera / Dave) & strict cross-chat isolation (`family-group` vs `dm-chuck`) | `python3 examples/03_group_vera_chuck_dave.py` |
| [04_minimal_companion.py](04_minimal_companion.py) | End-to-end 2-turn `recall -> compose -> reply -> remember` loop (mock default + optional OpenAI-compatible env vars) | `python3 examples/04_minimal_companion.py` |

Optional real LLM mode for `04_minimal_companion.py`:

```bash
EPISODA_API_KEY="your-key" EPISODA_BASE_URL="https://api.openai.com/v1" EPISODA_MODEL="gpt-4o-mini" \
  python3 examples/04_minimal_companion.py
```
