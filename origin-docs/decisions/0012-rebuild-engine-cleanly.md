# 0012. Build the engine package cleanly instead of copying the experiment

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm |

**Situation.** The engine works well, but its structure grew out of experiments. The owner asked us not to repeat its poor design, and agreed that wasteful steps may be fixed.

**Decision.** The new package gets a clean structure. Inefficient steps may be changed. The structure of the old code is not a model to follow.

## Why

* The current structure limits one process to one job, hides settings and is hard to test.

## Other options

* **Wrap the old code as it is:** quickest, but every weakness comes along.
* **Rewrite everything:** risks the accuracy that took 30 rounds to reach. See 0026 for the middle way.

## What it costs us

More work before the engine can be used in the product.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/engine-package.md](../design/engine-package.md)
* [0026. Move the engine in three checked steps](0026-move-engine-in-steps.md)
