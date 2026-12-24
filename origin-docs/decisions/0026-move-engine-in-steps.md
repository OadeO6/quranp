# 0026. Move the engine in three checked steps

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | firm |

**Situation.** The engine must be rebuilt cleanly (0012) without losing its accuracy.

**Decision.** First move the code unchanged, then rebuild the shell around it, then improve. Captions must be identical after the first two steps.

## Why

* If a caption changes, we know which step did it.
* The core that took 30 rounds of testing is never rewritten blindly.

## Other options

* **Rewrite from the design:** cleaner on paper, and very likely to lose accuracy that no document fully describes.
* **Move and clean up at once:** faster until the first caption changes.

## What it costs us

Untidy code lives on inside a clean shell for a while.

## Would change our mind

The core proving impossible to separate from its global state.

## See also

* [design/engine-move.md](../design/engine-move.md)
