# Примеры Episoda

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md) | **Русский**

Все примеры работают полностью офлайн без внешних API-ключей, используя `:memory:` или временные базы SQLite с автоматической очисткой.

| Пример | Что демонстрирует | Команда |
| --- | --- | --- |
| [01_governed_retraction.py](01_governed_retraction.py) | Двухосевой Critic Gate, `supersedes`, неразрушающий `retract_episode` и триггеры append-only | `python3 examples/01_governed_retraction.py` |
| [02_decay_and_protection.py](02_decay_and_protection.py) | Ограниченное экспоненциальное затухание при чтении (`floor=0.35`, `half_life=45d`) против `protected` (`1.0`) | `python3 examples/02_decay_and_protection.py` |
| [03_group_vera_chuck_dave.py](03_group_vera_chuck_dave.py) | Проверка атрибуции участников (Vera / Dave) и строгая изоляция между чатами (`family-group` vs `dm-chuck`) | `python3 examples/03_group_vera_chuck_dave.py` |
| [04_minimal_companion.py](04_minimal_companion.py) | Сквозной цикл из 2 ходов `recall -> compose -> reply -> remember` (офлайн-mock по умолчанию + опциональный OpenAI-совместимый API) | `python3 examples/04_minimal_companion.py` |

Опциональный режим с реальным LLM для `04_minimal_companion.py`:

```bash
EPISODA_API_KEY="your-key" EPISODA_BASE_URL="https://api.openai.com/v1" EPISODA_MODEL="gpt-4o-mini" \
  python3 examples/04_minimal_companion.py
```
