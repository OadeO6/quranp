# Overview

*Summary page. It combines details from the other files, and they win if something here disagrees. Last brought up to date: 2026-12-21.*

## What it is

A system that takes a video or audio file, finds the Quran recitation in it, and returns timed captions with a translation. A caller says "process this, on CPU" or "on GPU", follows the progress, and gets the result. Our backend's business logic will be that caller, for a simple mobile app first and a social platform later. We are in the design phase, and nothing is built yet. → [product and scope](context/product-and-scope.md)

## From request to result

There are two real pieces of work: **processing** the audio, and making the **translation** from a source. → [orchestration](design/orchestration.md)

1. A caller asks for a file to be processed on CPU or GPU, with a translation source. → [processing-interface](design/processing-interface.md)
2. We identify its audio. If it was processed before, on CPU or GPU, we go straight to step 5. → [intake-and-reuse](design/intake-and-reuse.md)
3. The job waits in the CPU or GPU queue. → [queues](design/queues.md)
4. A worker processes it: one of [our servers](design/cpu-nodes.md) or a [Modal account](design/gpu-accounts.md). No container is kept warm; one that is already running is used first.
5. The translation is made from the processing result, and the caller is told.

Processing is one piece: if its worker dies, it starts again on another. If the CPU queue is overwhelmed while the GPU side is idle, a little work may move across. → [cpu-to-gpu-moves](design/cpu-to-gpu-moves.md)

**Following it:** each job reports its progress, the time spent in each place, and whether it is stuck. → [progress-and-timing](design/progress-and-timing.md), [monitoring](design/monitoring.md)

## The services

Three systems, each with its own data ([0063](decisions/0063-three-systems.md)):

* **quranp's requests service**: the only door, with *files* and *translations* as modules inside it;
* **the job system** ("Jobline"): all background work, built to be reused in other projects, on Postgres laid out the way proven queues are ([job-system](design/job-system.md));
* **the processor**: the engine and what runs it.

CPU nodes and Modal accounts plug into the job system, all in the same way: a worker on our side asks for work and runs it, on its own server or as one Modal call per job. Only our own business backend calls the system. → [services](design/services.md), [jobs-service](design/jobs-service.md)

## The ideas that shape everything

* **The caller chooses CPU or GPU.** The system never asks why.
* **Things plug in:** servers, accounts, sources, storage, alert channels.
* **Asking twice is always safe.** The same question gives the same job, never a second one.
* **No paying for idle time**, because we are starting out.
* **Never do the expensive work twice.**
* **Each part knows only what is below it.** The engine doesn't know Modal exists.
* **The engine's accuracy is the most valuable thing we have.** We rebuild the shell around it and carry the core over in checked steps.

## Numbers worth remembering

| | |
|---|---|
| a 3 min recording, alone | about 67 s on a CPU server, about 6 s on a warm GPU |
| starting a GPU container | about 7 s |
| one GPU job at low traffic | about $0.01, mostly starting and stopping |
| one Modal account | up to 10 GPUs at once, $30 of credit a month |

→ [facts](context/facts.md), [scale-and-cost](context/scale-and-cost.md)

## Is the design complete?

Every part has a first version. What is left is listed in [open questions](open-questions.md): one question for the owner, a few details, and measurements that need the new engine package first. A sensible order for building is in [building-order](building-order.md).

## What comes later

Accounts, plans, payments, spending limits and everything social. → [later](later.md)
