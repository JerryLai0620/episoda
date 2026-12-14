# Episoda

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | **Español** | [Русский](README.ru.md)

**Un motor de memoria gobernado y nativo por episodios para agentes de IA y acompañantes digitales.**

Episoda almacena **Episodes** subjetivos —no registros crudos de chat— dentro de un libro contable SQLite de solo anexión (*append-only*). Cada escritura pasa por una compuerta única y un Critic Gate ortogonal de dos ejes, mientras que la recuperación combina búsqueda híbrida paralela con decaimiento acotado en tiempo de lectura (*Read-Time Decay*) y aislamiento estricto entre conversaciones.

---

## Principios de Diseño

1. **Auditabilidad Append-Only y Ciclo de Vida No Destructivo**
   - Los disparadores SQLite `BEFORE UPDATE` y `BEFORE DELETE` garantizan la inmutabilidad en `episodes`, `claims`, `episode_reviews`, `episode_links` y `episode_retractions`.
   - Los errores o hechos obsoletos se corrigen mediante enlaces **`supersedes`** y **`episode_retractions`**: quedan excluidos de la recuperación y de FTS5 de inmediato, pero siguen siendo legibles por ID para auditoría.
   - Los recuerdos rechazados pasan a cuarentena gobernada por revisión (`rejected` → ventana de gracia de 7 días → registro de auditoría con hash en `episode_tombstones`).
2. **Critic Gate Ortogonal de Dos Ejes (`episoda/critic.py`)**
   - **Eje 1 — Riesgo / Seguridad (`human` / `needs_revision`)**: `fact_conflict`, `attribution_conflict`, fallos en las compuertas `attribution` o `safety`, tipos/temas protegidos (`soul`, `decision`, `owner_profile`, `policy`) y marcadores de cambio de estado (`decision_flip`) requieren siempre revisión humana, sin importar el nivel de confianza.
   - **Eje 2 — Valor / Confianza (`drop` / `park` / `provisional` / `auto_approve`)**: los saludos puros, mensajes solo multimedia y ruido `low_value` de baja confianza se descartan; los elementos rutinarios inciertos permanecen recuperables como `provisional` (peso de gobernanza `× 0.85`); los hechos rutinarios seguros y verificados se aprueban automáticamente (`auto:1`).
3. **Recuperación Híbrida Paralela con Decaimiento en Tiempo de Lectura (`episoda/minimal/`)**
   - **Carriles Paralelos**: coincidencia léxica (`situation_class` + bigramas CJK / ASCII + expansión de sinónimos) ∥ SQLite FTS5 BM25 ∥ vectores coseno centrados a la media del corpus (`384` dims) ∥ expansión de grafos de 1 salto (`semantic`, `shared_tag`, `entity`, `supersedes`), fusionados mediante Reciprocal Rank Fusion (RRF).
   - **Read-Time Decay**: los Episodes no protegidos decaen únicamente al leer, sin mutar las filas almacenadas:
     $$w = \text{floor} + (1 - \text{floor}) \cdot 0.5^{\text{age\_days} / \text{half\_life\_days}}$$
     Con `half_life_days = 45.0` y `floor = 0.35` por defecto, los recuerdos antiguos nunca caen a cero, mientras que los Episodes `protected` (`tags` con `protected` o `kind` en `soul` / `decision` / `owner_profile` / `policy`) permanecen estrictamente en `1.0`.
4. **Atribución de Hablantes y Aislamiento entre Chats**
   - Las transcripciones multi-hablante verifican la atribución de declaraciones (`episoda/attribution.py`) para evitar confundir quién dijo qué en chats grupales.
   - Toda consulta de recuperación se restringe a `(chat = ? OR chat = '')`, evitando que recuerdos de mensajes directos privados se filtren a grupos.

---

## Arquitectura del Sistema

```mermaid
flowchart TD
    In["Mensajes Entrantes / Eventos Crudos"] --> Block["Bloque Abierto (Pausa / Cambio de Tema)"]
    Block --> Draft["Borrador de Episode (Formato de 4 Partes)"]
    Draft --> Critic{"Critic Gate Ortogonal de 2 Ejes"}

    Critic -->|"Eje 1: Conflicto / Protegido / Riesgo de Atribución"| Human["Revisión Humana (needs_revision)"]
    Critic -->|"Eje 2: Saludo / Ruido"| Drop["Drop / Park (Sin Episode)"]
    Critic -->|"Eje 2: Rutina Incierta"| Prov["Provisional (peso = 0.85)"]
    Critic -->|"Eje 2: Rutina Segura >= 0.78"| Auto["Auto-Approve (auto:1)"]

    Human -->|"Aprobado"| Ledger[("Libro SQLite Append-Only\nepisodes + episodes_fts")]
    Prov --> Ledger
    Auto --> Ledger

    Human -->|"Rechazado"| Quarantine["Cuarentena -> 7d Gracia -> Tombstone"]
    Ledger -->|"Corregido"| Supersede["Supersede + Retract (Auditable por ID)"]

    Query["Consulta (aislada por chat)"] --> Lanes["Carriles Paralelos:\nLéxico || FTS5 || Vector Centrado || Enlaces 1-Hop"]
    Ledger -->|"Compuerta de Lectura (NOT_RETRACTED & NOT_FORGOTTEN)"| Lanes
    Lanes --> RRF["Fusión RRF * Peso de Gobernanza"]
    RRF --> Decay{"Read-Time Decay\nprotected -> 1.0\nnormal -> [0.35, 1.0]"}
    Decay --> Evidence["Evidencia Ordenada"]
```

---

## Inicio Rápido

**Requisitos previos**: Python 3.10+ y cero dependencias externas para el núcleo (solo biblioteca estándar + SQLite FTS5).
Puedes ejecutarlo directamente desde la raíz del repositorio (`python3 -m episoda ...`) o instalarlo opcionalmente en modo editable con `pip install -e .`.

### 1. Ejecutar Ejemplos Offline (Sin Clave API)

Episoda incluye cuatro ejemplos autónomos sin conexión en [`examples/README.es.md`](examples/README.es.md):

```bash
python3 examples/01_governed_retraction.py
python3 examples/02_decay_and_protection.py
python3 examples/03_group_vera_chuck_dave.py
python3 examples/04_minimal_companion.py
```

### 2. Inicialización de Espacio de Trabajo por CLI

Inicializa un espacio `.episoda/` local guardando las preferencias de idioma y límites de comunicación como un Episode `protected`:

```bash
python3 -m episoda init \
  --dir .episoda \
  --lang es \
  --persona-rules "Comunícate en español; sé directo, honesto y sin halagos innecesarios." \
  --json

python3 -m episoda status --dir .episoda
python3 -m episoda recall "es persona boundaries" --dir .episoda
```

### 3. Configuración en Un Solo Prompt para Agentes (OpenCode / Claude Code)

Este repositorio incluye [`AGENTS.md`](AGENTS.md) y [`skills/episoda-setup/SKILL.md`](skills/episoda-setup/SKILL.md) (replicado en [`.opencode/skills/episoda-setup/SKILL.md`](.opencode/skills/episoda-setup/SKILL.md)). Pega una sola instrucción en OpenCode o Claude Code:

```text
Configura episoda y comunícate conmigo en español. Sé completamente directo, sin reservas ni halagos.
```

El agente inicializará automáticamente `.episoda/memory.db`, guardará tus reglas de idioma y anti-adulación como un Episode `protected` (`decay = 1.0`), verificará la recuperación y adoptará esas pautas de inmediato.

### 4. API Mínima en Python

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

## Estructura del Repositorio

| Ruta | Descripción |
| --- | --- |
| `episoda/` | Motor principal (`store.py`, `stance.py`, `critic.py`, `attribution.py`, `episode_format.py`, `links.py`, `vectors.py`, `workspace.py`, `cli.py`) |
| `episoda/minimal/` | Recuperación pura y decaimiento acotado en lectura (`recall.py`, `hybrid.py`, `gate.py`, `loop.py`, `express.py`) |
| `examples/` | 4 demostraciones offline sin claves API ([`examples/README.es.md`](examples/README.es.md)) |
| `skills/episoda-setup/` | Skill estándar de configuración para agentes (`SKILL.md`) |
| `.opencode/skills/episoda-setup/` | Espejo de skill compatible con OpenCode |
| `scripts/check_no_pii.py` | Escáner de datos personales e identificadores privados |
| `tests/` | Pruebas unitarias y pruebas smoke de los ejemplos |

## Pruebas y Escaneo PII

```bash
python3 -m pytest -q
python3 scripts/check_no_pii.py
```

## Licencia

MIT — ver [LICENSE](LICENSE).
