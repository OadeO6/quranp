# 0051. The engine makes regular marks, used for progress, stopping and noticing a hang

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** We need progress, a clean stop, and a way to notice stuck jobs. The design had three separate ways, and detecting stuck jobs depended on predicting how long a job should take.

**Decision.** The engine makes a mark whenever it completes something countable, at least every 15 s or so. Marks give the progress, are where it checks for a stop, and their absence means it is stuck.

## Why

* One mechanism instead of three.
* No prediction is needed to notice a hang, so it works from the first day and for any length.
* Three places in the engine cover 74–86 % of the time (F32).

## Other options

* **Counting repair passes:** their number isn't fixed, because a second round can happen (F36).
* **Only the expected time:** looks smooth, but is invented when something goes wrong.

## What it costs us

Marks have to be placed in the engine's longest loops. A short recording has few listening windows, so its progress is estimated between them.

## Would change our mind

A part of the engine that can't make marks often enough.

## See also

* [design/engine-running.md](../design/engine-running.md)
* [design/progress-and-timing.md](../design/progress-and-timing.md)
