# 0007. No container is kept alive without work

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm |

**Situation.** A warm container answers at once but is billed while it waits. Traffic will be low at first.

**Decision.** Nothing is kept warm. The idle wait is a setting, and it starts near the minimum. Cold starts rely on memory snapshots.

## Why

* We are starting out and can't pay for idle time.
* A start from the snapshot takes about 7 s, which is acceptable.
* At low traffic, starting and stopping is already most of what a job costs.

## Other options

* **Keep one container warm:** about $31 a day, for a gain of a few seconds a job.
* **A longer idle wait:** helps only when jobs arrive close together.

## What it costs us

Most jobs at low traffic wait about 7 s for the start.

## Would change our mind

Jobs arriving so often that containers rarely stop: a longer wait then costs little. Or Modal withdrawing GPU snapshots, which are experimental.

## See also

* [design/gpu-accounts.md](../design/gpu-accounts.md)
* [context/scale-and-cost.md](../context/scale-and-cost.md)
