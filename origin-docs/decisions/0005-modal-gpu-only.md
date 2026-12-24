# 0005. Modal runs GPU mode only

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm |

**Situation.** Modal can also run the engine in CPU mode, and an earlier draft used that for overflow.

**Decision.** No job ever runs in CPU mode on Modal.

## Why

* Modal credit is for GPU speed. CPU mode there would spend it on slow work.
* A busy GPU container costs about the same per hour of audio as a CPU server and is about ten times faster, so CPU on Modal has nothing to offer.

## Other options

* **CPU containers on Modal for overflow:** rejected for the reasons above.

## What it costs us

When our CPU servers are full, the only way out is the limited move to GPU.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/gpu-accounts.md](../design/gpu-accounts.md)
