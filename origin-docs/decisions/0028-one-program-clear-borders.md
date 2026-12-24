# 0028. The backend and the control part start as one program with clear borders

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0041](0041-processing-stands-alone.md), then [0047](0047-modular-services.md) | engineering | 2026-12-21 | likely |

> **Replaced the same day.** The business backend is not being designed now, so the processing system stands alone.

**Situation.** The design separates the backend (people) from the control part (jobs and machines). They could be separate services from the start.

**Decision.** One program, started as three processes: web, worker and scheduler. It runs on a small server that is always on and is not a CPU node. Inside, the two parts only use each other's interface.

## Why

* One thing to deploy, watch and repair while the team is small.
* Accepting a recording and setting its minutes aside can happen in one database step.
* Engine jobs use all of a server's CPU, so the app would slow down exactly when we are busy if they shared one.

## Other options

* **Separate services now:** more to run and more ways to fail, with no gain at this size.
* **Run it on a CPU node:** saves a small server, but costs us a responsive app.

## What it costs us

The border holds only if we respect it; nothing forces us. A check in the tests can help.

## Would change our mind

Two teams working on the two parts, or one part needing far more capacity than the other.

## See also

* [0041](0041-processing-stands-alone.md)
