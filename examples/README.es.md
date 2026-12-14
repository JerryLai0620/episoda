# Ejemplos de Episoda

[English](README.md) | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md) | [日本語](README.ja.md) | **Español** | [Русский](README.ru.md)

Todos los ejemplos funcionan completamente offline sin claves de API externas, usando `:memory:` o bases de datos SQLite temporales que se limpian automáticamente.

| Ejemplo | Demuestra | Comando |
| --- | --- | --- |
| [01_governed_retraction.py](01_governed_retraction.py) | Critic Gate de dos ejes, `supersedes`, `retract_episode` no destructivo y disparadores append-only | `python3 examples/01_governed_retraction.py` |
| [02_decay_and_protection.py](02_decay_and_protection.py) | Decaimiento exponencial acotado en lectura (`floor=0.35`, `half_life=45d`) vs `protected` (`1.0`) | `python3 examples/02_decay_and_protection.py` |
| [03_group_vera_chuck_dave.py](03_group_vera_chuck_dave.py) | Verificación de atribución multi-hablante (Vera / Dave) y aislamiento estricto entre chats (`family-group` vs `dm-chuck`) | `python3 examples/03_group_vera_chuck_dave.py` |
| [04_minimal_companion.py](04_minimal_companion.py) | Bucle completo de 2 turnos `recall -> compose -> reply -> remember` (mock por defecto + API compatible con OpenAI opcional) | `python3 examples/04_minimal_companion.py` |

Modo opcional con LLM real para `04_minimal_companion.py`:

```bash
EPISODA_API_KEY="your-key" EPISODA_BASE_URL="https://api.openai.com/v1" EPISODA_MODEL="gpt-4o-mini" \
  python3 examples/04_minimal_companion.py
```
