# 2026-12-23: where to start (engineering's suggestion, awaiting the owner's choice)

The owner asked which chunks of the [work-plan](../work-plan.md) to start together. This is engineering's suggestion. **Superseded on 2026-12-24 by [milestone 1](../milestones.md#milestone-1-the-foundation-connected-and-joblines-solid-core)**, agreed with the owner after two larger drafts: the foundation connected, the backend skeleton, health endpoints, logs, metrics and traces, and Jobline's core. The temporary adapter below is no longer part of the plan.

## Start together

| chunk | how much of it at first | why now |
|---|---|---|
| **Foundations** | the repository, the contracts written as OpenAPI and schemas with example messages, the one-command local setup, CI with the border checks | small, and every other chunk builds on it. Writing the contracts first is what lets the chunks below go on side by side without waiting for each other |
| **Engine package** | the move, then the new shell, with the caption replay gate | the riskiest and the longest chunk, and it depends on nothing else. Starting late would make it the thing everyone waits for |
| **Jobline, its core** | storage layout, client and worker APIs, direct claim, a simple placer (mode, fit, turns), lost and stuck timers, events out, the Python libraries, with the pretend worker, kill tests, simulated clock and contract tests built alongside | the heart of the system and the part most likely to have subtle failure bugs, so its tests start with it |
| **Requests service, a thin path** | guest tokens, register and upload straight to storage, confirm, the extract worker, request states, enqueue, receiving job events, asking for progress, the result; the command-line tool as its first client | against the pretend worker it shows the whole path working early, and a front end can be built against it |
| **One quick check** | can a Cloudflare R2 signed upload link pin the file size, and how is a multipart upload completed | an afternoon, and it settles the upload design before it is built |

## A shortcut worth taking

A **temporary engine adapter** in the CPU agent: its job handler calls today's engine worker (`quran_worker.py`, one JSON line in and out) on our own CPU server. Then the thin path gives **real captions end to end** within the first weeks, not only once the engine move is finished. It is thrown away the day the engine package passes its caption gate; because that gate demands identical captions, nobody downstream notices the switch. Its risk is that it stays: it is marked temporary from the first line.

## Next, once those stand

* **CPU agent** proper, on the new engine package.
* **GPU side**, first with one Modal account (its tests spend credit, so each run is announced with its cost).
* **Queue rules**: CPU-to-GPU moves, failing clearly, the daily GPU limit, reruns. Jobline's core makes them small additions.
* **Monitoring** beyond the metrics Jobline already gives, **releases**, and **hosting** for a first shared server.
* **Measurements**: M7 as soon as Jobline runs; M4 before choosing CPU servers; M3 with *translations*.

## Left for later on purpose

GPU before CPU works end to end; the NATS transport; a shadow run for releases; engine speed ideas. Each waits for something above it or for a measurement.
