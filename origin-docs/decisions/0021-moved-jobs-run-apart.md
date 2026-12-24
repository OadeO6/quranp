# 0021. Moved jobs run in their own containers

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | likely |

> **2026-12-22, while GPU containers take one job each** ([0058](0058-one-job-per-gpu-container.md)): a moved job can never share a container with a GPU job, so no separate Modal function is needed. The GPU worker still keeps their own limit and leaves GPUs free for GPU jobs. If containers go back to two jobs, this decision applies again in full.

**Situation.** Decision 0006 says moved jobs must never affect GPU jobs. Modal puts jobs into any running container with a free place, so a GPU job could land beside a moved one.

**Decision.** Moved jobs use a separate deployment of the same code: one container at most, one job in it, and a few GPUs always left free.

## Why

* A GPU job never shares a container with a moved one.
* The cost of the separation is small: about 3 cents an hour with the limit fully used.

## Other options

* **Use the normal containers:** saves the extra start, but a GPU job could wait behind a moved job or run slower beside it.

## What it costs us

A moved job always has its own start and idle wait.

## Would change our mind

Shared models that let a container take a second job at once, together with a small measured slowdown (M2, M6).

## See also

* [design/cpu-to-gpu-moves.md](../design/cpu-to-gpu-moves.md)
* [0006. An overwhelmed CPU queue may pass a little work to idle GPUs](0006-cpu-to-gpu-moves.md)
