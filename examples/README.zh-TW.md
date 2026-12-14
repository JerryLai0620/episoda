# Episoda 範例集

[English](README.md) | **繁體中文** | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md) | [Русский](README.ru.md)

所有範例皆可在無任何外部 API 金鑰的狀況下完全離線執行，使用 `:memory:` 或執行後自動清理的暫存 SQLite 資料庫。

| 範例 | 展示內容 | 執行指令 |
| --- | --- | --- |
| [01_governed_retraction.py](01_governed_retraction.py) | 雙軸 Critic Gate、`supersedes` 取代、非破壞性 `retract_episode` 撤回與 append-only 不可變觸發器 | `python3 examples/01_governed_retraction.py` |
| [02_decay_and_protection.py](02_decay_and_protection.py) | 有界讀取時指數衰減（`floor=0.35`、`half_life=45d`）與 `protected` 核心豁免（`1.0`） | `python3 examples/02_decay_and_protection.py` |
| [03_group_vera_chuck_dave.py](03_group_vera_chuck_dave.py) | 多發言人歸屬檢查（Vera / Dave）與嚴格跨對話隔離（`family-group` 與 `dm-chuck`） | `python3 examples/03_group_vera_chuck_dave.py` |
| [04_minimal_companion.py](04_minimal_companion.py) | 端到端 2 輪 `recall -> compose -> reply -> remember` 迴圈（預設離線 mock，可選配 OpenAI-compatible API） | `python3 examples/04_minimal_companion.py` |

`04_minimal_companion.py` 選配真實 LLM API 模式：

```bash
EPISODA_API_KEY="your-key" EPISODA_BASE_URL="https://api.openai.com/v1" EPISODA_MODEL="gpt-4o-mini" \
  python3 examples/04_minimal_companion.py
```
