# 0011. The engine stays at version 0 until launch, and every result can be traced

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm |

**Situation.** The engine will keep changing before the official launch.

**Decision.** The version is 0 for now. Real versions start around the official deployment. Every result must lead back to the engine that made it.

## Why

* Version numbers before launch would promise a stability we don't have.
* Traceability is needed from the first day to explain a wrong caption.

## Other options

* **Number every change now:** many versions that mean nothing to anyone.

## What it costs us

"0" can't tell two results apart, so an exact build has to be recorded beside it (0024).

## Would change our mind

The official launch.

## See also

* [design/results-and-versions.md](../design/results-and-versions.md)
* [0024. Record the exact build, and version the two engine halves separately](0024-build-and-two-versions.md)
