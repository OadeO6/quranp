# 0027. Python for the control part and the machines; data formats described in JSON Schema

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0047](0047-modular-services.md) | engineering | 2026-12-14 | likely |

> **Replaced on 2026-12-21.** Services may use different languages. Describing the data between them independently of any language still holds.

**Situation.** The engine is Python. The backend's language and framework have not been chosen.

**Decision.** The control part and the node runtime are written in Python. What passes between parts is described in JSON Schema, so the backend can use any language.

## Why

* The parts next to the engine share its types and tools.
* The choice for the backend stays open.

## Other options

* **Decide the backend's language now:** nothing depends on it yet.

## What it costs us

Possibly two languages in the project.

## Would change our mind

The backend being written in Python too: the schemas could then be generated from code.

## See also

* [0047](0047-modular-services.md)
