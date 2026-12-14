# Episoda サンプル集

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | **日本語** | [Español](README.es.md) | [Русский](README.ru.md)

すべてのサンプルは外部 API キーなしで完全にオフライン実行でき、`:memory:` または実行後に自動削除される一時 SQLite データベースを使用します。

| サンプル | 内容 | 実行コマンド |
| --- | --- | --- |
| [01_governed_retraction.py](01_governed_retraction.py) | 二軸 Critic Gate、`supersedes` による置換、非破壊的 `retract_episode`、および追記専用トリガー | `python3 examples/01_governed_retraction.py` |
| [02_decay_and_protection.py](02_decay_and_protection.py) | 有界な読み取り時指数減衰（`floor=0.35`、`half_life=45d`）と `protected` 保護例外（`1.0`） | `python3 examples/02_decay_and_protection.py` |
| [03_group_vera_chuck_dave.py](03_group_vera_chuck_dave.py) | 複数話者の帰属検証（Vera / Dave）およびチャット間の厳格な分離（`family-group` と `dm-chuck`） | `python3 examples/03_group_vera_chuck_dave.py` |
| [04_minimal_companion.py](04_minimal_companion.py) | 2 ターンの `recall -> compose -> reply -> remember` 最小ループ（デフォルト mock、環境変数で OpenAI 互換 API に対応） | `python3 examples/04_minimal_companion.py` |

`04_minimal_companion.py` で実際の LLM API を利用する場合：

```bash
EPISODA_API_KEY="your-key" EPISODA_BASE_URL="https://api.openai.com/v1" EPISODA_MODEL="gpt-4o-mini" \
  python3 examples/04_minimal_companion.py
```
