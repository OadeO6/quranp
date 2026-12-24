# 0048. Four services: requests, files, jobs, translations

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0063](0063-three-systems.md) | engineering | 2026-12-21 | likely |

> **Challenged on 2026-12-23.** Since [0059](0059-all-background-work-is-jobs.md), extraction runs as a background job on background workers, so *files* no longer uses the CPU itself. Engineering has proposed two services at first instead of four; it waits for the owner ([challenges](../open-questions.md#challenges)).

**Situation.** Decision 0047 asks for modular services. Where to cut is up to engineering.

**Decision.** Four services, each with its own database: *requests*, *files*, *jobs* and *translations*. They ask each other over HTTP and announce changes with stored events. At first they share one small server and one database server. *Jobs* is written in Go, the others in Python.

## Why

* Each has data of its own, or different needs: *files* uses the CPU in bursts, *translations* needs memory, *jobs* must never stop.
* *Jobs* knows nothing about the Quran, files or callers. That makes the most delicate part small and testable.
* Callers see only one door.

## Other options

* **Fewer (requests and jobs together):** mixes what callers want with how machines are used, and these will change for different reasons.
* **More (a service each for scheduling, watching, progress, events):** they would all need the same data, so they would be one service in pieces.
* **A message broker from the start:** one more system to run. Stored events over HTTP are enough for four services.
* **Jobs in Python:** possible, but Go suits a service that runs without pause and holds many connections open.
* **Jobs in Rust:** also a good fit, but slower to write and change, and its extra speed isn't needed.

## What it costs us

A request touches several services, so following it needs a shared number in every call and log line.

## Would change our mind

Two services always changing together (join them), or one with two clearly different jobs (split it).

## See also

* [design/services.md](../design/services.md)
* [specs/data.md](../specs/data.md)
* [0017. One Postgres database holds the jobs and the queues](0017-postgres-for-jobs-and-queues.md)
