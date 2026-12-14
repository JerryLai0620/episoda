# Episoda

[English](README.md) | **繁體中文** | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | [Español](README.es.md) | [Русский](README.ru.md)

**專為 AI Agent 與夥伴系統打造的受治理 Episode 原生記憶引擎。**

Episoda 將主觀情節（**Episodes**）——而非原始聊天流水帳——儲存在只增不減（append-only）的 SQLite 帳本中。每次記憶寫入都會經過單一寫入閘門與雙軸正交審查（Critic Gate），而檢索階段則結合多路平行混合搜尋、有界讀取時衰減（Read-Time Decay）以及嚴格的跨對話隔離。

---

## 核心設計原則

1. **只增不減的可審計帳本與非破壞性生命週期**
   - 透過 SQLite `BEFORE UPDATE` 與 `BEFORE DELETE` 觸發器強制保護 `episodes`、`claims`、`episode_reviews`、`episode_links` 與 `episode_retractions` 不可篡改。
   - 錯誤或過時的事實透過 **`supersedes`** 關聯與 **`episode_retractions`** 更正——立即從召回與 FTS5 索引排除，但仍可依 ID 查詢保留審計紀錄。
   - 被拒絕的記憶會進入審查驅動的隔離流程（`rejected` → 7 天寬限期 → `episode_tombstones` 內容雜湊審計紀錄）。
2. **雙軸正交 Critic Gate（`episoda/critic.py`）**
   - **軸 1 — 風險／安全（`human` / `needs_revision`）**：凡涉及 `fact_conflict`、`attribution_conflict`、未通過 `attribution` 或 `safety` 閘門、受保護類型／主題（`soul`、`decision`、`owner_profile`、`policy`），或狀態翻轉字眼（`decision_flip`），不論信心分數高低一律交由人工覆核。
   - **軸 2 — 價值／信心（`drop` / `park` / `provisional` / `auto_approve`）**：純寒暄、純媒體與低信心 `low_value` 雜訊會直接丟棄；具具體線索但信心偏低的日常內容以 `provisional`（`× 0.85` 治理權重）保留供召回；通過所有閘門的低風險日常事實則自動核准（`auto:1`）。
3. **平行混合檢索與有界讀取時衰減（`episoda/minimal/`）**
   - **平行通道**：詞彙比對（`situation_class` + 中英雙字元／ASCII + 同義詞展開）∥ SQLite FTS5 BM25 ∥ 語料中心化餘弦向量（`384` 維）∥ 1-hop 型別圖譜擴展（`semantic`、`shared_tag`、`entity`、`supersedes`），並以 Reciprocal Rank Fusion（RRF）融合排序。
   - **讀取時衰減（Read-Time Decay）**：未受保護的 Episode 僅在讀取排序時計算衰減，絕不更動底層資料列：
     $$w = \text{floor} + (1 - \text{floor}) \cdot 0.5^{\text{age\_days} / \text{half\_life\_days}}$$
     預設 `half_life_days = 45.0`、`floor = 0.35`，確保舊記憶不會歸零消失；而標記為 `protected` 的核心記憶（`tags` 含 `protected` 或 `kind` 屬於 `soul` / `decision` / `owner_profile` / `policy`）權重嚴格維持 `1.0`。
4. **發言人歸屬檢查與跨對話隔離**
   - 多人對話會檢查發言人歸屬（`episoda/attribution.py`），避免在群組摘要中將不同成員說過的話張冠李戴。
   - 每次檢索查詢皆嚴格限定 `(chat = ? OR chat = '')`，確保私聊（DM）記憶絕不外洩至群組對話。

---

## 系統架構圖

```mermaid
flowchart TD
    In["輸入訊息 / 原始事件"] --> Block["對話區塊彙整 (靜默間隔 / 話題切換偵測)"]
    Block --> Draft["Episode 草稿 (四段式格式閘門)"]
    Draft --> Critic{"雙軸正交 Critic Gate"}

    Critic -->|"軸 1: 事實矛盾 / 保護主題 / 歸屬風險"| Human["人工覆核 (needs_revision)"]
    Critic -->|"軸 2: 寒暄 / 無資訊雜訊"| Drop["Drop / Park (不寫入 Episode)"]
    Critic -->|"軸 2: 信心不足的安全日常"| Prov["Provisional (治理權重 = 0.85)"]
    Critic -->|"軸 2: 低風險日常 >= 0.78"| Auto["Auto-Approve (auto:1)"]

    Human -->|"核准 (Approved)"| Ledger[("Append-Only SQLite 帳本\nepisodes + episodes_fts")]
    Prov --> Ledger
    Auto --> Ledger

    Human -->|"拒絕 (Rejected)"| Quarantine["隔離 -> 7 天寬限期 -> Tombstone 墓碑"]
    Ledger -->|"事實更正"| Supersede["Supersede + Retract (保留審計紀錄)"]

    Query["檢索查詢 (依 chat 隔離)"] --> Lanes["平行檢索通道:\n詞彙 || FTS5 || 中心化向量 || 1-Hop 圖譜"]
    Ledger -->|"讀取閘門 (NOT_RETRACTED & NOT_FORGOTTEN)"| Lanes
    Lanes --> RRF["RRF 融合 * 治理權重"]
    RRF --> Decay{"讀取時衰減\nprotected -> 1.0\n一般記憶 -> [0.35, 1.0]"}
    Decay --> Evidence["最終排序證據"]
```

---

## 快速開始

**前置條件**：Python 3.10+，核心引擎零外部套件依賴（僅使用標準函式庫與 SQLite FTS5）。
可直接於 repo 根目錄執行（`python3 -m episoda ...`），或選配可編輯安裝 `pip install -e .`。

### 1. 執行離線範例（零 API Key）

Episoda 內附四支可完全離線秒跑的範例腳本，詳見 [`examples/README.zh-TW.md`](examples/README.zh-TW.md)：

```bash
python3 examples/01_governed_retraction.py
python3 examples/02_decay_and_protection.py
python3 examples/03_group_vera_chuck_dave.py
python3 examples/04_minimal_companion.py
```

### 2. CLI 工作區初始化

一鍵初始化本機 `.episoda/` 工作區，並將語言偏好與溝通邊界寫入為 `protected` 保護記憶：

```bash
python3 -m episoda init \
  --dir .episoda \
  --lang zh-TW \
  --persona-rules "使用國語交流；直接坦誠、不保留、不討好迎合" \
  --json

python3 -m episoda status --dir .episoda
python3 -m episoda recall "語言偏好 溝通風格" --dir .episoda
```

### 3. 給 Coding Agent（OpenCode / Claude Code）的一句話啟動配置

本專案內建 [`AGENTS.md`](AGENTS.md) 與 [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md)（同步鏡像於 [`.opencode/skills/episoda-setup/SKILL.md`](.opencode/skills/episoda-setup/SKILL.md)）。直接在 OpenCode 或 Claude Code 中輸入一句話即可自動完成配置：

```text
請你配置 episoda，並用國語跟我交流，過程中不需要有任何保留或者討好。
```

Agent 會自動建立 `.episoda/memory.db`、將你的語言與反迎合邊界存入 `protected` Episode（`decay = 1.0`）、驗證讀寫召回正常，並立即套用該交流規範。

### 4. 最小 Python API 範例

```python
from episoda import Stance, Store, hybrid_recall, render_body

store = Store(":memory:")
stance = Stance(store, actor="owner")

ep = stance.remember(
    title="架構決策：採用 SQLite FTS5",
    body=render_body(
        content="採用 SQLite FTS5 搭配中英雙字元分詞進行本地檢索。",
        thread="儲存引擎選型",
        understanding="單檔本機持久化可維持記憶系統完全獨立與可攜。",
        response="啟用 FTS5 全文索引與只增不減觸發器。",
    ),
    kind="curated",
    chat="project-core",
    tags=("architecture", "protected"),
    anchors=("SQLite", "FTS5", "architecture"),
    narrative_summary="選定 SQLite FTS5 作為本機混合檢索引擎。",
    subjective_thought="零外部資料庫依賴讓部署與測試更穩定。",
    situation_class="工作",  # canonical situation class ("work")
)
stance.review_episode(ep.id, "approved", note="Confirmed", reviewer="owner")

hits = hybrid_recall(store, "SQLite FTS5", chat="project-core")
print([h.title for h in hits])
```

---

## 目錄結構

| 路徑 | 說明 |
| --- | --- |
| `episoda/` | 核心引擎（`store.py`、`stance.py`、`critic.py`、`attribution.py`、`episode_format.py`、`links.py`、`vectors.py`、`workspace.py`、`cli.py`） |
| `episoda/minimal/` | 純函式檢索與有界讀取時衰減（`recall.py`、`hybrid.py`、`gate.py`、`loop.py`、`express.py`） |
| `examples/` | 4 支零金鑰離線範例（[`examples/README.zh-TW.md`](examples/README.zh-TW.md)） |
| `skills/episoda-setup/` | 標準 Coding Agent 配置技能（`SKILL.md`） |
| `.opencode/skills/episoda-setup/` | OpenCode 相容技能鏡像 |
| `scripts/check_no_pii.py` | 專案零個資與私密殘留掃描腳本 |
| `tests/` | 核心單元測試與範例執行煙霧測試 |

## 執行測試與個資掃描

```bash
python3 -m pytest -q
python3 scripts/check_no_pii.py
```

## 授權條款

MIT — 詳見 [LICENSE](LICENSE)。
