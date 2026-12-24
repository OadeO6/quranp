# 0040. The caller says CPU or GPU with every request

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** Decision 0032 proposed a function and plan settings to choose the mode. The owner: that is ordinary business logic; the system only has to let the caller specify it.

**Decision.** Every request names its mode. The processing system doesn't know or ask why.

## Why

* Business rules can change without touching the processing system.
* It is the simplest interface that does the job.

## Other options

* **A chooser inside the processing system (0032):** puts business rules in the wrong place.
* **Let the scheduler choose the fastest:** would spend GPU credit without anyone having decided it.

## What it costs us

A caller must always choose. The one exception, moving CPU jobs, follows the owner's own rule (0006).

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/processing-interface.md](../design/processing-interface.md)
* [0001. Queues are split by CPU and GPU, not by free and paid](0001-queues-by-mode.md)
