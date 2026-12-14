# Episoda 示例集

[English](README.md) | [繁體中文](README.zh-TW.md) | **简体中文** | [日本語](README.ja.md) | [Español](README.es.md) | [Русский](README.ru.md)

所有示例均可在无任何外部 API 密钥的情况下完全离线运行，使用 `:memory:` 或执行后自动清理的临时 SQLite 数据库。

| 示例 | 演示内容 | 运行命令 |
| --- | --- | --- |
| [01_governed_retraction.py](01_governed_retraction.py) | 双轴 Critic Gate、`supersedes` 取代、非破坏性 `retract_episode` 撤回与 append-only 不可变触发器 | `python3 examples/01_governed_retraction.py` |
| [02_decay_and_protection.py](02_decay_and_protection.py) | 有界读取时指数衰减（`floor=0.35`、`half_life=45d`）与 `protected` 核心豁免（`1.0`） | `python3 examples/02_decay_and_protection.py` |
| [03_group_vera_chuck_dave.py](03_group_vera_chuck_dave.py) | 多发言人归属校验（Vera / Dave）与严格跨对话隔离（`family-group` 与 `dm-chuck`） | `python3 examples/03_group_vera_chuck_dave.py` |
| [04_minimal_companion.py](04_minimal_companion.py) | 端到端 2 轮 `recall -> compose -> reply -> remember` 循环（默认离线 mock，可选配 OpenAI-compatible API） | `python3 examples/04_minimal_companion.py` |

`04_minimal_companion.py` 可选配真实 LLM API 模式：

```bash
EPISODA_API_KEY="your-key" EPISODA_BASE_URL="https://api.openai.com/v1" EPISODA_MODEL="gpt-4o-mini" \
  python3 examples/04_minimal_companion.py
```
