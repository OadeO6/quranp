# 0062. When no worker of the chosen mode can work, the request fails with a clear error

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-23 | firm |

> **Widened the same day to both modes** (owner, round 2): when no node is alive, CPU requests fail with `cpu_unavailable` under the same rule. Every failed job is kept so it can be run again later ([0064](0064-failed-jobs-kept-for-rerun.md)).

**Situation.** The design sent GPU jobs to the CPU queue when every Modal account was down or out of credit, unless the caller asked to wait. That was engineering's default, and the owner had never confirmed it. Asked, the owner said: "no, it should just fail with a clear error."

**Decision.**

* **A GPU request never runs on CPU by itself.** When no GPU account can work, new GPU requests fail at once, and GPU jobs already waiting fail too. The reason is `gpu_unavailable`, with a message saying GPU processing is unavailable right now.
* **The caller decides what happens next:** try again later, or send the request again in CPU mode. That is business logic.
* **"Can't work" is not "busy".**
  * When all GPUs are in use, jobs wait in the GPU queue as before (Q8: queue, and show the expected wait).
  * "Can't work" means no GPU worker has been usable (down, out of credit, failing or paused) for longer than a short grace period. The grace period is a [setting](../specs/settings.md), starting at 2 minutes, so a brief hiccup fails nothing.
* **Jobs already running on a GPU carry on.** A request whose audio was processed before still gets its result, because reuse needs no GPU.

## Why

* **The caller chose GPU, and the system should keep that promise or say clearly that it can't.** Quietly running on CPU would hand a paying user a result many times slower without them knowing why.
* **It protects the CPU servers.** A burst of GPU work falling onto the much smaller CPU side would slow down every CPU user too.
* **It keeps the system's rule simple:** the caller chooses the mode, and the system never changes it on its own. CPU-to-GPU moves stay the only exception, and they go towards the faster mode, within the owner's limits.

## Other options

* **Fall back to CPU by default, with "wait" as an option** (the earlier default): silent slowness, and a flood risk for the CPU side.
* **Wait until a GPU account comes back:** requests could hang for hours with nobody told.

## What it costs us

* A GPU outage now shows up to users as failures, unless the business backend resends in CPU mode.
* The `fell_back_to_cpu` event and the "wait" option are gone.

## Would change our mind

The business backend asking for an automatic fallback for some users. That would be a per-request choice made by the caller, never a default.

## See also

* [design/queues.md](../design/queues.md#if-no-worker-of-the-mode-can-work)
* [design/failures.md](../design/failures.md)
* [0040. The caller says CPU or GPU with every request](0040-caller-chooses-the-mode.md)
