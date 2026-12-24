# 0001. Queues are split by CPU and GPU, not by free and paid

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-12 | firm |

**Situation.** Free users will mostly run on CPU and paying users on GPU, so it was tempting to build a free queue and a paid queue.

**Decision.** There is a CPU queue and a GPU queue. The caller, which is our backend's business logic, picks the mode for each job. The queues know nothing about user plans.

## Why

* What limits us is CPU and GPU capacity, so that is what the queues should describe.
* The owner may want a particular free user's job on the GPU. That must be a choice in the backend, not a change to the queues.

## Other options

* **A queue per plan:** ties a business rule to the machinery; every new plan would change the system.

## What it costs us

The backend has to choose a mode for every job.

## Would change our mind

A third kind of machine that neither queue describes well.

## See also

* [design/queues.md](../design/queues.md)
