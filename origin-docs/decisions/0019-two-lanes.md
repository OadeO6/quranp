# 0019. People who are waiting go before background work

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0065](0065-no-lanes.md) | engineering | 2026-12-14 | likely |

**Situation.** After an important engine fix we may want to redo many old results.

**Decision.** Each queue has a lane for work someone waits for and a lane for background work, which runs only when the first is empty.

## Why

* Redoing old results never slows down a user.

## Other options

* **A priority number per job:** more flexible, but numbers tend to creep upwards and nobody knows what they mean.

## What it costs us

Background work may wait a long time on busy days.

## Would change our mind

A real need for a third level.

## See also

* [design/queues.md](../design/queues.md)
