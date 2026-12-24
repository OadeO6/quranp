# 0054. GPU containers ask for work themselves; connectors only start them

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0057](0057-gpu-workers-on-our-side.md) | engineering | 2026-12-22 | likely |

> **Replaced on 2026-12-22.** The owner judged the risk to credit too high and wants nothing complicated on Modal ([0057](0057-gpu-workers-on-our-side.md)).

**Situation.** Connectors took a job, started a Modal call for it, and Modal chose the container. Inside, the container had to route jobs between its two engines and hold one back while the second engine loaded. Across accounts, nothing filled running containers first (Q23).

**Decision.** A container is started without a job, against a start ticket from the *jobs* service. Each of its engine places asks for work like a CPU server's. The container ends itself after the idle wait.

## Why

* One way of handing out work for every machine.
* Running containers are filled first across all accounts, with nothing extra.
* The second place asks only when it is ready, so no job waits behind a loading engine.
* The routing logic in today's container disappears, and the idle wait becomes ours to set.
* A Modal call may last up to 24 hours (F37), so a container can work through many jobs.

## Other options

* **One Modal call per job (before):** Modal chooses the container, but can't see our other accounts, and its containers need their own routing.
* **Modal's queue features:** they would tie our scheduling to one provider.

## What it costs us

We start containers ourselves, and a container that wrongly stays alive costs money. Three limits guard against that: the idle wait, a longest life, and Modal's time limit. Cost is counted per container, not per call.

## Would change our mind

Modal starting our containers clearly slower than it starts calls, or charging for them differently.

## See also

* [design/jobs-service.md](../design/jobs-service.md)
* [specs/worker-protocol.md](../specs/worker-protocol.md)
* [0049. Every server and every Modal account plugs in the same way](0049-workers-plug-in.md)
