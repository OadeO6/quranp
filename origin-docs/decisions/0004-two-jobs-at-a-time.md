# 0004. Two jobs at a time per CPU server and per GPU container

| status | decided by | date | how sure |
|---|---|---|---|
| current for CPU servers; for GPU containers replaced by [0058](0058-one-job-per-gpu-container.md) | owner | 2026-12-13 | firm |

> **2026-12-22:** GPU containers take one job for now ([0058](0058-one-job-per-gpu-container.md)), so that nothing on Modal has to share jobs out. CPU servers stay at two.

**Situation.** Measured in the engine's Round 30, with one to four jobs at a time.

**Decision.** Two, as a setting for each server and account.

## Why

* On a 4 vCPU server, two was fastest overall; three and four gained nothing.
* On the A10G, two gave most of the gain. A third added a little and a fourth nothing.
* A job that runs alone is not slowed down.

## Other options

* **One:** wastes the GPU while a job does CPU work.
* **Three or more:** more memory for little or nothing.

## What it costs us

Each job takes longer while it shares a machine (F4).

## Would change our mind

A bigger server or GPU, or models shared between jobs (idea 2 in the engine speed ideas).

## See also

* [context/facts.md](../context/facts.md)
* [design/cpu-nodes.md](../design/cpu-nodes.md)
