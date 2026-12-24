# 0025. One list of events per job; each machine times its own steps

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | likely |

**Situation.** Progress, time spent and stuck jobs (0010) could be three separate mechanisms. The clocks of different machines disagree.

**Decision.** Every job has one list of events, and all three are worked out from it. Machines send how long a step took, not when it happened.

## Why

* One source, so the three can't contradict each other.
* No false times caused by clocks that differ.

## Other options

* **Read the logs:** breaks whenever a message changes.
* **A separate monitoring product:** useful later for charts, but the job's own state belongs with the job.

## What it costs us

More rows to store. Old events can be reduced to the time record.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/progress-and-timing.md](../design/progress-and-timing.md)
* [specs/jobs-and-events.md](../specs/jobs-and-events.md)
