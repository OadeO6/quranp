# 0057. GPU workers run on our side; Modal only processes

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-22 | firm |

**Situation.** Decision 0054 let GPU containers ask for work themselves, which meant they started without a job and stayed alive while they asked. The owner saw a risk to credit, and wants nothing complicated on Modal.

**Decision.** Like the CPU agent, there is a GPU worker: one per Modal account, running on our side. It asks for jobs, makes one Modal call per job, follows its progress, cancels it if needed, and looks after the account. On Modal, a call only receives audio, processes it, and returns the result.

## Why

* **A mistake costs one job at most.** Every call ends with its job and has a time limit fitted to its recording. No container can be left running by our code.
* **Modal stays simple.** No keys to our system, no decisions, nothing that talks to our services. Progress goes into Modal's own queue (F38).
* **CPU and GPU work the same way:** a worker on our side asks for work and runs it.

## Other options

* **Containers that ask for work (0054):** fills running containers first by itself. But a container lives on while it asks, and a bug could keep one alive for up to an hour, about $1.30 each time.
* **The container reports progress to our services directly:** needs a key and network calls on Modal, which is more logic there.

## What it costs us

* Filling running containers first across accounts is a guess. Each worker knows whether its account had a call in the last few seconds. When the guess is wrong, a job pays one cold start, about 7 s.
* If a worker dies between starting a call and saving its ID, that one call runs unseen and its job is done again. That costs one job's worth of GPU time, and happens rarely.

## Would change our mind

Traffic so steady that guessing wrong about running containers costs noticeably.

## See also

* [design/jobs-service.md](../design/jobs-service.md#gpu-workers)
* [specs/worker-protocol.md](../specs/worker-protocol.md)
* [0054. GPU containers ask for work themselves](0054-containers-ask-for-work.md)
