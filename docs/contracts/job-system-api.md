# Job system API: the clients' side

*Draft.* What a project's services (for us, *requests* and its modules) ask of the [job system](../job-system.md). Workers use the other side: [worker-protocol](worker-protocol.md). Both are HTTP and JSON described in OpenAPI 3.1; every call carries a client or worker key and a `traceparent`.

**The exact contract is code:** `jobline/api/client.yaml`, with example messages beside it that both sides' tests read. This page says what it means.

## Calls

| call | answer |
|---|---|
| **enqueue**: kind, key, **holder**, input, and for placed kinds: pool, fairness key, size; optionally `force`, expiry | the job. With a key that already exists: the same job, which the caller now also holds; if it is done, its result |
| **get**: a job | state, progress, times, attempts |
| **release**: a holder no longer needs a job | the job is cancelled when no holder is left |
| **failed**: a filter (kind, reason, pool, time) | the failed jobs, latest first |
| **rerun**: one job, or a filter; who asks; up to which moment of failure; optionally another pool | the jobs put back in their queue, tries reset |
| **wait estimate**: a pool (comes with the CPU-to-GPU moves) | the expected wait for a new job, in seconds |

**Every call may be repeated.** Asking again as the same holder gives the job that holder got before, even if it has failed since; a new try is a rerun, or another holder asking ([0076](../decisions.md#the-job-system)). A key whose last job failed or was cancelled starts a new job for a new holder.

From Python the enqueue is `jobs.enqueue(tx, kind, key, input, …)` inside the caller's own database transaction; the client library's outbox and relay make the call ([consistency](../consistency.md)).

**Joining in another pool.** When a holder enqueues an existing key that is still waiting, naming another pool, the job moves to that pool if the kind's configuration allows it. quranp allows `cpu` → `gpu` only: a GPU request doesn't inherit a CPU wait.

## Events out

The job system sends each holder's project a CloudEvents 1.0 webhook, signed as Standard Webhooks describes ([0078](../decisions.md#the-job-system)), whenever a job changes state: `jobline.job_changed`, with the job ID, kind, key, the holders, from, to, the attempt, the failure, and the result when done. Events are recorded with the change and repeated until received; each has an ID. The events of one job arrive in order, and each carries a number that grows with every change of that job.

## What quranp sends

| kind | key | input | pool and fairness |
|---|---|---|---|
| `process` | audio hash + options + minimum accepted version ([data](data.md#the-key-that-prevents-double-work)) | place of the working audio, length, options, place to write the result | `cpu` or `gpu`; fairness key = the caller's guest identity; size = seconds of audio |
| `extract` | file hash + extractor version | place of the file, the length limit | its own pool; no fairness key |

The job system never opens the audio or the result. It hands their places to a worker.

## Changing a contract

* The description and example messages of every call live in `jobline/api/` in the repository. The tests on **both** sides use the same examples, so a mismatch shows before anything is deployed.
* A message may gain fields; a receiver ignores what it doesn't know. Programs can then be updated one at a time, in any order.
* Removing a field or changing its meaning takes three steps: send both, move everyone over, remove the old one.
