# 0058. One job per GPU container, for now

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-22 | firm for now; to be revisited |

**Situation.** Decision 0004 set two jobs at a time per CPU server and per GPU container. With GPU workers on our side and nothing complicated on Modal ([0057](0057-gpu-workers-on-our-side.md)), two jobs in one container would need logic inside it to share them between its two engines. Today's container has that logic.

**Decision.** One job per GPU container for now. CPU servers keep two at a time.

## Why

* No logic on Modal for sharing jobs out.
* At launch traffic the second place would rarely be used: it needs about 30 s to load after a cold start (F9), and a container stops 5 s after its last job.

## Other options

* **Two per container (0004):** about 30 % cheaper per hour of audio under steady traffic (F2), but needs that logic inside the container.

## What it costs us

Under steady traffic, GPU work costs about 1.5 times as much per hour of audio as with two per container: about $0.06 instead of $0.04 (F2, F21). At low traffic there is almost no difference, because most of a job's cost is starting and stopping.

## Would change our mind

**To come back to** ([later](../later.md#engineering-choices-to-revisit)):
* GPU traffic steady enough that containers often have two jobs waiting; or
* the engine able to run two jobs in one process with shared models ([engine-running](../design/engine-running.md)). Then two per container needs no logic of its own on Modal.

## See also

* [0004. Two jobs at a time per CPU server and per GPU container](0004-two-jobs-at-a-time.md)
* [design/gpu-accounts.md](../design/gpu-accounts.md)
