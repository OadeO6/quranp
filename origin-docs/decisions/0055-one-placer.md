# 0055. One placer hands out all jobs, one after another

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-22 | likely |

> **Narrowed on 2026-12-23.** "All jobs" now means all *processing* jobs. Background jobs such as extraction are taken directly by their workers, without the placer ([0059](0059-all-background-work-is-jobs.md)).

**Situation.** Several parts handing out jobs at the same time would have to agree on turns and the move limit.

**Decision.** One part of the *jobs* service decides who gets which job. A spare takes over if it stops; only one can hold the database lock.

## Why

* Turns and limits are exact, and there are no races.
* Simple to reason about and to test with a simulated clock.
* Fast enough: a few milliseconds per decision, against a few jobs per second.

## Other options

* **Every place takes its own job from the database:** a common pattern, but fairness between users and the move limit get hard to keep exact.

## What it costs us

One placer limits how fast jobs can be handed out. That is very far from our numbers.

## Would change our mind

Hundreds of jobs a second.

## See also

* [design/jobs-service.md](../design/jobs-service.md)
