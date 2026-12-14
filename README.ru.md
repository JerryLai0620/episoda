# Episoda

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md) | **Русский**

**Управляемый эпизодно-ориентированный движок памяти для ИИ-агентов и компаньонов.**

Episoda сохраняет субъективные эпизоды (**Episodes**), а не сырые логи чата, в журнале SQLite формата только-добавление (*append-only*). Каждая запись проходит через единый шлюз записи и ортогональный двухосевой Critic Gate, а поиск объединяет параллельный гибридный поиск, ограниченное затухание при чтении (*Read-Time Decay*) и строгую изоляцию между чатами.

---

## Основные принципы архитектуры

1. **Append-Only аудит и неразрушающий жизненный цикл**
   - Триггеры SQLite `BEFORE UPDATE` и `BEFORE DELETE` обеспечивают неизменяемость таблиц `episodes`, `claims`, `episode_reviews`, `episode_links` и `episode_retractions`.
   - Ошибки и устаревшие факты исправляются через связи **`supersedes`** и **`episode_retractions`**: они немедленно исключаются из поиска и FTS5, но остаются доступными по ID для аудита.
   - Отклонённые воспоминания переходят в карантин по результатам ревью (`rejected` → льготный период 7 дней → хеш-запись аудита в `episode_tombstones`).
2. **Ортогональный двухосевой Critic Gate (`episoda/critic.py`)**
   - **Ось 1 — Риск / Безопасность (`human` / `needs_revision`)**: `fact_conflict`, `attribution_conflict`, непройденные проверки `attribution` или `safety`, защищённые типы/темы (`soul`, `decision`, `owner_profile`, `policy`) и маркеры смены решения (`decision_flip`) всегда направляются человеку независимо от уверенности.
   - **Ось 2 — Ценность / Уверенность (`drop` / `park` / `provisional` / `auto_approve`)**: приветствия, пустые медиасообщения и шум `low_value` с низкой уверенностью отбрасываются; сомнительные рутинные записи сохраняются как `provisional` (вес управления `× 0.85`); проверенные безопасные рутинные факты одобряются автоматически (`auto:1`).
3. **Параллельный гибридный поиск с Read-Time Decay (`episoda/minimal/`)**
   - **Параллельные каналы**: лексический поиск (`situation_class` + CJK-биграммы / ASCII + расширение синонимов) ∥ SQLite FTS5 BM25 ∥ центрированные по среднему корпуса косинусные векторы (`384` измерений) ∥ графовое расширение на 1 шаг (`semantic`, `shared_tag`, `entity`, `supersedes`) с объединением через Reciprocal Rank Fusion (RRF).
   - **Read-Time Decay**: незащищённые эпизоды затухают только во время чтения, без изменения сохранённых строк:
     $$w = \text{floor} + (1 - \text{floor}) \cdot 0.5^{\text{age\_days} / \text{half\_life\_days}}$$
     По умолчанию `half_life_days = 45.0` и `floor = 0.35`, поэтому старые записи никогда не обнуляются, а защищённые (`protected` в `tags` или `kind` из `soul` / `decision` / `owner_profile` / `policy`) строго сохраняют вес `1.0`.
4. **Атрибуция говорящих и изоляция чатов**
   - Для многопользовательских транскриптов проверяется принадлежность реплик (`episoda/attribution.py`), чтобы не смешивать высказывания разных участников группы.
   - Каждый поисковый запрос ограничен `(chat = ? OR chat = '')`, что исключает утечку личных сообщений (DM) в групповые чаты.

---

## Архитектура системы

```mermaid
flowchart TD
    In["Входящие сообщения / Сырые события"] --> Block["Открытый блок (Пауза / Смена темы)"]
    Block --> Draft["Черновик Episode (4-частный формат)"]
    Draft --> Critic{"Двухосевой Critic Gate"}

    Critic -->|"Ось 1: Конфликт / Защита / Риск атрибуции"| Human["Проверка человеком (needs_revision)"]
    Critic -->|"Ось 2: Приветствие / Шум"| Drop["Drop / Park (Без Episode)"]
    Critic -->|"Ось 2: Неуверенная рутина"| Prov["Provisional (вес = 0.85)"]
    Critic -->|"Ось 2: Безопасная рутина >= 0.78"| Auto["Auto-Approve (auto:1)"]

    Human -->|"Одобрено"| Ledger[("SQLite-журнал Append-Only\nepisodes + episodes_fts")]
    Prov --> Ledger
    Auto --> Ledger

    Human -->|"Отклонено"| Quarantine["Карантин -> 7д льготы -> Tombstone"]
    Ledger -->|"Исправлено"| Supersede["Supersede + Retract (Аудит по ID)"]

    Query["Поисковый запрос (изоляция по chat)"] --> Lanes["Параллельные каналы:\nЛексика || FTS5 || Центрированный вектор || 1-Hop связи"]
    Ledger -->|"Шлюз чтения (NOT_RETRACTED & NOT_FORGOTTEN)"| Lanes
    Lanes --> RRF["RRF-слияние * Вес управления"]
    RRF --> Decay{"Read-Time Decay\nprotected -> 1.0\nобычные -> [0.35, 1.0]"}
    Decay --> Evidence["Ранжированные результаты"]
```

---

## Быстрый старт

**Требования**: Python 3.10+ и ноль внешних зависимостей для ядра (только стандартная библиотека + SQLite FTS5).
Запускайте команды напрямую из корня репозитория (`python3 -m episoda ...`) или установите пакет в режиме разработки: `pip install -e .`.

### 1. Запуск офлайн-примеров (без API-ключей)

Четыре автономных офлайн-примера находятся в [`examples/README.ru.md`](examples/README.ru.md):

```bash
python3 examples/01_governed_retraction.py
python3 examples/02_decay_and_protection.py
python3 examples/03_group_vera_chuck_dave.py
python3 examples/04_minimal_companion.py
```

### 2. Инициализация рабочего пространства через CLI

Инициализируйте локальное пространство `.episoda/`, сохранив языковые предпочтения и границы общения как защищённый (`protected`) эпизод:

```bash
python3 -m episoda init \
  --dir .episoda \
  --lang ru \
  --persona-rules "Общайся на русском языке; отвечай прямо, честно и без лести." \
  --json

python3 -m episoda status --dir .episoda
python3 -m episoda recall "ru persona boundaries" --dir .episoda
```

### 3. Настройка Coding Agent (OpenCode / Claude Code) одним запросом

Репозиторий включает [`AGENTS.md`](AGENTS.md) и [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md) (зеркало в [`.opencode/skills/episoda-setup/SKILL.md`](.opencode/skills/episoda-setup/SKILL.md)). Достаточно одной фразы в OpenCode или Claude Code:

```text
Настрой episoda и общайся со мной на русском языке. Будь максимально прямым, без умалчивания и без лести.
```

Агент автоматически создаст `.episoda/memory.db`, сохранит язык и правила анти-подхалимства в `protected` Episode (`decay = 1.0`), проверит поиск и сразу применит заданный стиль общения.

### 4. Минимальный Python API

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

## Структура репозитория

| Путь | Описание |
| --- | --- |
| `episoda/` | Ядро (`store.py`, `stance.py`, `critic.py`, `attribution.py`, `episode_format.py`, `links.py`, `vectors.py`, `workspace.py`, `cli.py`) |
| `episoda/minimal/` | Чистый поиск и ограниченное затухание при чтении (`recall.py`, `hybrid.py`, `gate.py`, `loop.py`, `express.py`) |
| `examples/` | 4 офлайн-демонстрации без API-ключей ([`examples/README.ru.md`](examples/README.ru.md)) |
| `skills/episoda-setup/` | Стандартный skill настройки для агентов (`SKILL.md`) |
| `.opencode/skills/episoda-setup/` | Зеркало skill для OpenCode |
| `scripts/check_no_pii.py` | Сканер персональных данных и приватных идентификаторов |
| `tests/` | Модульные тесты и smoke-тесты примеров |

## Запуск тестов и PII-проверки

```bash
python3 -m pytest -q
python3 scripts/check_no_pii.py
```

## Лицензия

MIT — см. [LICENSE](LICENSE).
