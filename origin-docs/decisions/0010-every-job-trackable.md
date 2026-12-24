# 0010. Every job shows its progress, its times, and whether it is stuck

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm |

**Situation.** Today the engine says nothing until it is finished, and a hung job looks like a slow one.

**Decision.** Progress is tracked for every job, even if roughly. Stuck jobs are noticed. The time spent in each place is recorded, including the queue.

## Why

* Users need to know their job is moving.
* We can't improve waiting times that we don't measure.

## Other options

* **Only a "running" state:** cheap, but answers none of these questions.

## What it costs us

The engine must report its steps, which it doesn't do today.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/progress-and-timing.md](../design/progress-and-timing.md)
* [0025. One list of events per job; each machine times its own steps](0025-events-timed-locally.md)
