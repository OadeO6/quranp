# 0041. The processing system stands alone, with its own interface

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0047](0047-modular-services.md) | engineering | 2026-12-21 | likely |

> **Replaced on 2026-12-21.** The owner wants modular services instead of one program. That the business backend stays outside and calls this system still holds.

**Situation.** Decision 0028 put the business backend and the control part into one program. That business backend is no longer being designed now (0039).

**Decision.** The processing system is a program of its own with a small interface. The business logic will call it, as any other caller would. It is one program started as three processes (web, worker, scheduler) on a small server that is always on and is not a CPU node.

## Why

* It can be built, tested and used now, before the rest exists.
* The business backend can later use any language or framework.
* Two products can share it.

## Other options

* **One program with the business backend (0028):** less to run later, but ties this work to choices not yet made.
* **A separate service for each part:** more to run and more ways to fail, with no gain at this size.

## What it costs us

Later there will be two programs, talking over the network.

## Would change our mind

The business backend turning out to be tiny and written in Python too: they could then be joined.

## See also

* [0047](0047-modular-services.md)
