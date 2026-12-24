# 0050. All models behind one small interface

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** Each engine process loads its own copy of all models. On a GPU this costs about 5 GB per process, and the second process isn't ready until about 30 s after a cold start.

**Decision.** The engine reaches every model through one small interface, the "ears". Whether the models live in the same process or in another one becomes a detail behind it.

## Why

* The engine already uses its models through only a few functions, so the border is nearly there.
* Both ways of sharing become possible, and we can measure which is better instead of guessing now.
* Tests can use prepared answers in place of real models.

## Other options

* **Decide now for one way of sharing:** we don't know yet how much two jobs in one process would slow each other down.
* **Leave it as it is:** works, but keeps the 30 s and the 5 GB per place.

## What it costs us

A little work in the part of the engine we want to touch least. It must give identical captions.

## Would change our mind

Measuring that neither way of sharing beats today's separate processes (M2).

## See also

* [design/engine-running.md](../design/engine-running.md)
* [design/engine-speed-ideas.md](../design/engine-speed-ideas.md)
