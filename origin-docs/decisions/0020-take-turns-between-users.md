# 0020. Users take turns

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | likely |

> **Since [0065](0065-no-lanes.md)** there are no lanes, so turns are taken across the whole queue.

**Situation.** With first come, first served, one person sending 50 recordings blocks everyone after them.

**Decision.** Turns go round between users, oldest job first for each.

## Why

* Someone with one recording is served soon, whatever others send.
* It treats free and paying users alike, as decision 0001 asks.

## Other options

* **First come, first served:** simplest, and unfair in exactly this case.
* **Shortest first:** lowest average wait, but long recordings might never run.

## What it costs us

A person who sends many recordings waits longer for the last one.

## Would change our mind

People being confused by the order, or using many accounts to jump ahead.

## See also

* [design/queues.md](../design/queues.md)
