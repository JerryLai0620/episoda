# Episoda

[English](README.md) | [繁體中文](README.zh-TW.md) | **简体中文** | [日本語](README.ja.md) | [Español](README.es.md) | [Русский](README.ru.md)

**专为 AI Agent 与伙伴系统打造的受治理 Episode 原生记忆引擎。**

Episoda 将主观情节（**Episodes**）——而非原始聊天流水账——存储在只增不减（append-only）的 SQLite 账本中。每次记忆写入都会经过单一写入闸门与双轴正交审查（Critic Gate），而检索阶段则结合多路并行混合搜索、有界读取时衰减（Read-Time Decay）以及严格的跨对话隔离。

---

## 核心设计原则

1. **只增不减的可审计账本与非破坏性生命周期**
   - 通过 SQLite `BEFORE UPDATE` 与 `BEFORE DELETE` 触发器强制保护 `episodes`、`claims`、`episode_reviews`、`episode_links` 与 `episode_retractions` 不可篡改。
   - 错误或过时的事实通过 **`supersedes`** 关联与 **`episode_retractions`** 更正——立即从召回与 FTS5 索引中排除，但仍可按 ID 查询并保留审计记录。
   - 被拒绝的记忆会进入审查驱动的隔离流程（`rejected` → 7 天宽限期 → `episode_tombstones` 内容哈希审计记录）。
2. **双轴正交 Critic Gate（`episoda/critic.py`）**
   - **轴 1 — 风险／安全（`human` / `needs_revision`）**：凡涉及 `fact_conflict`、`attribution_conflict`、未通过 `attribution` 或 `safety` 闸门、受保护类型／主题（`soul`、`decision`、`owner_profile`、`policy`），或状态翻转关键词（`decision_flip`），无论置信度高低一律交由人工复核。
   - **轴 2 — 价值／置信度（`drop` / `park` / `provisional` / `auto_approve`）**：纯寒暄、纯媒体与低置信度 `low_value` 噪声会直接丢弃；包含具体线索但置信度偏低的日常内容以 `provisional`（`× 0.85` 治理权重）保留供召回；通过所有闸门的低风险日常事实则自动核准（`auto:1`）。
3. **并行混合检索与有界 Read-Time Decay（`episoda/minimal/`）**
   - **并行通道**：词法匹配（`situation_class` + 中英双字切分／ASCII + 同义词展开）∥ SQLite FTS5 BM25 ∥ 语料中心化余弦向量（`384` 维）∥ 1-hop 类型图谱扩展（`semantic`、`shared_tag`、`entity`、`supersedes`），并以 Reciprocal Rank Fusion（RRF）融合排序。
   - **Read-Time Decay**：未受保护的 Episode 仅在读取排序时计算衰减，绝不改动底层数据行：
     $$w = \text{floor} + (1 - \text{floor}) \cdot 0.5^{\text{age\_days} / \text{half\_life\_days}}$$
     默认 `half_life_days = 45.0`、`floor = 0.35`，确保旧记忆不会归零消失；而标记为 `protected` 的核心记忆（`tags` 含 `protected` 或 `kind` 属于 `soul` / `decision` / `owner_profile` / `policy`）权重严格维持 `1.0`。
4. **发言人归属校验与跨对话隔离**
   - 多人对话会检查发言人归属（`episoda/attribution.py`），避免在群组摘要中将不同成员说过的话张冠李戴。
   - 每次检索查询均严格限定 `(chat = ? OR chat = '')`，确保私聊（DM）记忆绝不泄露至群组对话。

---

## 系统架构图

```mermaid
flowchart TD
    In["输入消息 / 原始事件"] --> Block["对话区块归集 (静默间隔 / 话题切换检测)"]
    Block --> Draft["Episode 草稿 (四段式格式闸门)"]
    Draft --> Critic{"双轴正交 Critic Gate"}

    Critic -->|"轴 1: 事实矛盾 / 保护主题 / 归属风险"| Human["人工复核 (needs_revision)"]
    Critic -->|"轴 2: 寒暄 / 无信息噪声"| Drop["Drop / Park (不写入 Episode)"]
    Critic -->|"轴 2: 置信度不足的安全日常"| Prov["Provisional (治理权重 = 0.85)"]
    Critic -->|"轴 2: 低风险日常 >= 0.78"| Auto["Auto-Approve (auto:1)"]

    Human -->|"核准 (Approved)"| Ledger[("Append-Only SQLite 账本\nepisodes + episodes_fts")]
    Prov --> Ledger
    Auto --> Ledger

    Human -->|"拒绝 (Rejected)"| Quarantine["隔离 -> 7 天宽限期 -> Tombstone 墓碑"]
    Ledger -->|"事实更正"| Supersede["Supersede + Retract (保留审计记录)"]

    Query["检索查询 (按 chat 隔离)"] --> Lanes["并行检索通道:\n词法 || FTS5 || 中心化向量 || 1-Hop 图谱"]
    Ledger -->|"读取闸门 (NOT_RETRACTED & NOT_FORGOTTEN)"| Lanes
    Lanes --> RRF["RRF 融合 * 治理权重"]
    RRF --> Decay{"Read-Time Decay\nprotected -> 1.0\n普通记忆 -> [0.35, 1.0]"}
    Decay --> Evidence["最终排序证据"]
```

---

## 快速开始

**前置条件**：Python 3.10+，核心引擎零外部包依赖（仅使用标准库与 SQLite FTS5）。
可直接于仓库根目录运行（`python3 -m episoda ...`），或可选配可编辑安装 `pip install -e .`。

### 1. 运行离线示例（零 API Key）

Episoda 内附四支可完全离线秒跑的示例脚本，详见 [`examples/README.zh-CN.md`](examples/README.zh-CN.md)：

```bash
python3 examples/01_governed_retraction.py
python3 examples/02_decay_and_protection.py
python3 examples/03_group_vera_chuck_dave.py
python3 examples/04_minimal_companion.py
```

### 2. CLI 工作区初始化

一键初始化本地 `.episoda/` 工作区，并将语言偏好与沟通边界写入为 `protected` 保护记忆：

```bash
python3 -m episoda init \
  --dir .episoda \
  --lang zh-CN \
  --persona-rules "使用简体中文交流；直接坦诚、不保留、不讨好迎合" \
  --json

python3 -m episoda status --dir .episoda
python3 -m episoda recall "zh-CN persona boundaries" --dir .episoda
```

### 3. 给 Coding Agent（OpenCode / Claude Code）的一句话启动配置

本项目内置 [`AGENTS.md`](AGENTS.md) 与 [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md)（同步镜像于 [`.opencode/skills/episoda-setup/SKILL.md`](.opencode/skills/episoda-setup/SKILL.md)）。直接在 OpenCode 或 Claude Code 中输入一句话即可自动完成配置：

```text
请你配置 episoda，并用简体中文跟我交流，过程中不需要有任何保留或者讨好。
```

Agent 会自动创建 `.episoda/memory.db`、将你的语言与反迎合边界存入 `protected` Episode（`decay = 1.0`）、验证读写召回正常，并立即套用该交流规范。

### 4. 最小 Python API 示例

```python
from episoda import Stance, Store, hybrid_recall, render_body

store = Store(":memory:")
stance = Stance(store, actor="owner")

ep = stance.remember(
    title="架构决策：采用 SQLite FTS5",
    body=render_body(
        content="采用 SQLite FTS5 搭配中英双字分词进行本地检索。",
        thread="存储引擎选型",
        understanding="单文件本地持久化可保持记忆系统完全独立与可移植。",
        response="启用 FTS5 全文索引与只增不减触发器。",
    ),
    kind="curated",
    chat="project-core",
    tags=("architecture", "protected"),
    anchors=("SQLite", "FTS5", "architecture"),
    narrative_summary="选定 SQLite FTS5 作为本地混合检索引擎。",
    subjective_thought="零外部数据库依赖让部署与测试更稳定。",
    situation_class="工作",  # canonical situation class ("work")
)
stance.review_episode(ep.id, "approved", note="Confirmed", reviewer="owner")

hits = hybrid_recall(store, "SQLite FTS5", chat="project-core")
print([h.title for h in hits])
```

---

## 目录结构

| 路径 | 说明 |
| --- | --- |
| `episoda/` | 核心引擎（`store.py`、`stance.py`、`critic.py`、`attribution.py`、`episode_format.py`、`links.py`、`vectors.py`、`workspace.py`、`cli.py`） |
| `episoda/minimal/` | 纯函数检索与有界 Read-Time Decay（`recall.py`、`hybrid.py`、`gate.py`、`loop.py`、`express.py`） |
| `examples/` | 4 支零密钥离线示例（[`examples/README.zh-CN.md`](examples/README.zh-CN.md)） |
| `skills/episoda-setup/` | 标准 Coding Agent 配置技能（`SKILL.md`） |
| `.opencode/skills/episoda-setup/` | OpenCode 兼容技能镜像 |
| `scripts/check_no_pii.py` | 仓库零个人隐私与私有标识扫描脚本 |
| `tests/` | 核心单元测试与示例运行冒烟测试 |

## 运行测试与隐私扫描

```bash
python3 -m pytest -q
python3 scripts/check_no_pii.py
```

## 许可证

MIT — 详见 [LICENSE](LICENSE)。
