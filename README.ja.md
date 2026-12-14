# Episoda

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | **日本語** | [Español](README.es.md) | [Русский](README.ru.md)

**AI エージェントおよびコンパニオンのための、統制された Episode ネイティブ・メモリエンジン。**

Episoda は生のチャットログではなく、主観的な **Episodes** を追記専用（append-only）の SQLite 台帳に保存します。すべての記憶書き込みは単一の書き込みゲートと直交二軸 Critic Gate を通過し、検索時には並列ハイブリッド検索、有界な読み取り時減衰（Read-Time Decay）、および厳格なチャット間分離を組み合わせます。

---

## コア設計原則

1. **追記専用の監査性と非破壊ライフサイクル**
   - SQLite の `BEFORE UPDATE` / `BEFORE DELETE` トリガーにより、`episodes`、`claims`、`episode_reviews`、`episode_links`、`episode_retractions` の不変性を保証します。
   - 誤りや古い事実は **`supersedes`** リンクと **`episode_retractions`** によって訂正されます。検索および FTS5 からは即座に除外されますが、監査用として ID による参照は維持されます。
   - 却下された記憶はレビュー駆動の隔離フロー（`rejected` → 7 日間の猶予期間 → `episode_tombstones` のハッシュ監査記録）へ進みます。
2. **直交二軸 Critic Gate（`episoda/critic.py`）**
   - **軸 1 — リスク／安全性（`human` / `needs_revision`）**：`fact_conflict`、`attribution_conflict`、`attribution` または `safety` ゲートの失敗、保護対象の種類／トピック（`soul`、`decision`、`owner_profile`、`policy`）、および状態反転キーワード（`decision_flip`）は信頼度にかかわらず必ず人間によるレビューへ回されます。
   - **軸 2 — 価値／信頼度（`drop` / `park` / `provisional` / `auto_approve`）**：単なる挨拶やメディアのみ、低信頼度の `low_value` ノイズは自動的に破棄されます。具体的な手掛かりを含む低信頼度の日常会話は `provisional`（`× 0.85` のガバナンス重み）として保持され、全ゲートを通過した安全な日常事実は自動承認（`auto:1`）されます。
3. **有界な読み取り時減衰を伴う並列ハイブリッド検索（`episoda/minimal/`）**
   - **並列レーン**：語彙マッチング（`situation_class` + CJK バイグラム／ASCII + 同義語展開）∥ SQLite FTS5 BM25 ∥ コーパス平均中心化コサインベクトル（`384` 次元）∥ 1-hop 型付きリンク展開（`semantic`、`shared_tag`、`entity`、`supersedes`）を Reciprocal Rank Fusion（RRF）で統合します。
   - **読み取り時減衰（Read-Time Decay）**：保護されていない Episode は保存データを書き換えることなく、読み取り時のランキング計算でのみ減衰します：
     $$w = \text{floor} + (1 - \text{floor}) \cdot 0.5^{\text{age\_days} / \text{half\_life\_days}}$$
     デフォルトは `half_life_days = 45.0`、`floor = 0.35` で、古い記憶もゼロにはなりません。一方、`protected` 指定の記憶（`tags` に `protected` を含む、または `kind` が `soul` / `decision` / `owner_profile` / `policy`）は常に `1.0` に固定されます。
4. **発話者帰属チェックとチャット間分離**
   - 複数話者のトランスクリプトでは発話者主張の整合性（`episoda/attribution.py`）を検証し、グループチャットで別人の発言が混同されるのを防ぎます。
   - すべての検索クエリは `(chat = ? OR chat = '')` に厳密スコープされ、個人 DM の記憶がグループ会話へ漏洩しません。

---

## システムアーキテクチャ

```mermaid
flowchart TD
    In["受信メッセージ / 生イベント"] --> Block["オープンブロック (無音間隔 / 話題転換検出)"]
    Block --> Draft["Episode ドラフト (4部構成フォーマットゲート)"]
    Draft --> Critic{"直交二軸 Critic Gate"}

    Critic -->|"軸 1: 矛盾 / 保護対象 / 帰属リスク"| Human["人間レビュー (needs_revision)"]
    Critic -->|"軸 2: 挨拶 / ノイズ"| Drop["Drop / Park (Episode 作成なし)"]
    Critic -->|"軸 2: 低信頼度の安全日常"| Prov["Provisional (重み = 0.85)"]
    Critic -->|"軸 2: 安全な日常事実 >= 0.78"| Auto["Auto-Approve (auto:1)"]

    Human -->|"承認 (Approved)"| Ledger[("追記専用 SQLite 台帳\nepisodes + episodes_fts")]
    Prov --> Ledger
    Auto --> Ledger

    Human -->|"却下 (Rejected)"| Quarantine["隔離 -> 7日猶予 -> Tombstone 監査記録"]
    Ledger -->|"訂正"| Supersede["Supersede + Retract (ID 監査保持)"]

    Query["検索クエリ (chat スコープ分離)"] --> Lanes["並列検索レーン:\n語彙 || FTS5 || 中心化ベクトル || 1-Hop リンク"]
    Ledger -->|"読み取りゲート (NOT_RETRACTED & NOT_FORGOTTEN)"| Lanes
    Lanes --> RRF["RRF 統合 * ガバナンス重み"]
    RRF --> Decay{"読み取り時減衰\nprotected -> 1.0\n通常記憶 -> [0.35, 1.0]"}
    Decay --> Evidence["最終ランキング結果"]
```

---

## クイックスタート

**前提条件**：Python 3.10 以上。コアエンジンは外部依存ゼロ（Python 標準ライブラリ + SQLite FTS5 のみ）で動作します。
リポジトリルートから直接実行（`python3 -m episoda ...`）できるほか、任意で `pip install -e .` による編集可能インストールも可能です。

### 1. オフラインサンプルの実行（API キー不要）

API キーなしで即座に動作する 4 つのオフラインサンプルを用意しています（[`examples/README.ja.md`](examples/README.ja.md)）：

```bash
python3 examples/01_governed_retraction.py
python3 examples/02_decay_and_protection.py
python3 examples/03_group_vera_chuck_dave.py
python3 examples/04_minimal_companion.py
```

### 2. CLI ワークスペース初期化

ローカルの `.episoda/` ワークスペースを初期化し、言語設定とコミュニケーション境界を `protected` Episode として保存します：

```bash
python3 -m episoda init \
  --dir .episoda \
  --lang ja \
  --persona-rules "日本語で会話すること。遠回しなお世辞や迎合をせず、率直かつ誠実に答えること。" \
  --json

python3 -m episoda status --dir .episoda
python3 -m episoda recall "ja persona boundaries" --dir .episoda
```

### 3. Coding Agent（OpenCode / Claude Code）向けワンプロンプト設定

本リポジトリには [`AGENTS.md`](AGENTS.md) および [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md)（[`.opencode/skills/episoda-setup/SKILL.md`](.opencode/skills/episoda-setup/SKILL.md) にミラー配置）が含まれています。OpenCode や Claude Code に次の指示をそのまま貼り付けるだけで自動設定されます：

```text
episoda を設定して、日本語で会話してください。お世辞や遠慮は一切不要で、率直にお願いします。
```

エージェントが `.episoda/memory.db` を自動初期化し、言語設定とアンチ迎合ルールを `protected` Episode（`decay = 1.0`）として保存・検証し、直ちにその方針で応答を開始します。

### 4. 最小 Python API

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

## リポジトリ構成

| パス | 説明 |
| --- | --- |
| `episoda/` | コアエンジン（`store.py`、`stance.py`、`critic.py`、`attribution.py`、`episode_format.py`、`links.py`、`vectors.py`、`workspace.py`、`cli.py`） |
| `episoda/minimal/` | 純粋な検索および有界読み取り時減衰（`recall.py`、`hybrid.py`、`gate.py`、`loop.py`、`express.py`） |
| `examples/` | API キー不要のオフラインデモ 4 本（[`examples/README.ja.md`](examples/README.ja.md)） |
| `skills/episoda-setup/` | コーディングエージェント向け標準設定スキル（`SKILL.md`） |
| `.opencode/skills/episoda-setup/` | OpenCode 互換スキルミラー |
| `scripts/check_no_pii.py` | 個人情報・機密識別子スキャナ |
| `tests/` | ユニットテストおよびサンプル実行スモークテスト |

## テストと PII スキャンの実行

```bash
python3 -m pytest -q
python3 scripts/check_no_pii.py
```

## ライセンス

MIT — 詳細は [LICENSE](LICENSE) を参照してください。
