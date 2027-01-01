# Job system API: the clients' side

*Draft.* What a project's services (for us, *requests* and its modules) ask of the [job system](../job-system.md). Workers use the other side: [worker-protocol](worker-protocol.md). Both are HTTP and JSON described in OpenAPI 3.1; every call carries a client or worker key and a `traceparent`.

**The exact contract is code:** `jobline/api/client.yaml`, with example messages beside it that both sides' tests read. This page says what it means.

## Calls

| call | answer |
|---|---|
| **enqueue**: kind, key, **holder**, input, and for placed kinds: pool, fairness key, size; optionally an expiry | the job. With a key that already exists: the same job, which the caller now also holds; if it is done, its result |
| **get**: a job | state, progress, times, attempts |
| **release**: a holder no longer needs a job | the job is cancelled when no holder is left. Like an enqueue it can be saved in the caller's own transaction and delivered by the relay ([0091](../decisions.md#the-job-system)) |
| **failed**: a filter (kind, reason, pool, time) | the failed jobs, latest first |
| **rerun**: one job, or a filter; who asks; up to which moment of failure; optionally another pool | the jobs put back in their queue, tries reset |
| **wait estimate**: a pool (comes with the CPU-to-GPU moves) | the expected wait for a new job, in seconds |

**Every call may be repeated.** Asking again as the same holder gives the job that holder got before, even if it has failed since; a new try is a rerun, or another holder asking ([0076](../decisions.md#the-job-system)). A key whose last job failed or was cancelled starts a new job for a new holder.

**Whoever asks is told.** The answer of an enqueue reaches the relay, not the service that asked. So every new holder also gets an event saying where the job stands, with the result if it was done long ago ([0079](../decisions.md#the-job-system)).

From Python the enqueue is `jobs.enqueue(tx, kind, key, holder, input, …)` inside the caller's own database transaction; the client library's outbox and relay make the call ([consistency](../consistency.md)).

**Joining** keeps the job's input, size and fairness key; the later expiry counts, and none beats any. A job that was being stopped because nobody needed it is wanted again.

**Joining in another pool.** When a new holder joins a job that is still waiting and names another pool, the job moves there once that pool has a usable worker, if the kind's configuration allows it or the pool it waits in has none. quranp allows `cpu` → `gpu` only: a GPU request doesn't inherit a CPU wait.

**When a pool can't work,** each holder that asked for it hears that its job `failed` with `pool_unavailable`. That holds for the `holders` the event names, up to 500 in one event; the same job may go on for others who asked for another pool ([0089](../decisions.md#the-job-system)). When nobody is left who asked for another, the job itself fails with that reason, and those who are still waiting hear it by the same `jobline.job_changed`: there is no second type of event for it.

## Events out

The job system sends each holder's project a CloudEvents 1.0 webhook, signed as Standard Webhooks describes ([0078](../decisions.md#the-job-system)), whenever a job changes state: `jobline.job_changed`, with the job ID, kind, key, the holders, from, to, the attempt, the failure, and the result when done. An event without `from` answers a new holder: this is where the job stands. All events of a job belong to the trace of whoever asked for it first; only that first answer to a later holder is in the holder's own trace. Events are recorded with the change and repeated until received; each has an ID. The events of one job arrive in order, and each carries a number that grows with every change of that job.

## What quranp sends

| kind | key | input | pool and fairness |
|---|---|---|---|
| `process` | audio hash + options + minimum accepted version ([data](data.md#the-key-that-prevents-double-work)) | place of the working audio, length, options, place to write the result | `cpu` or `gpu`; fairness key = the caller's guest identity; size = seconds of audio |
| `extract` | file ID + the content's tag + extractor version ([data](data.md#the-key-that-prevents-double-work)) | place of the file, the content's tag, the length limit, the folder that takes the working audio, the extractor version | a pool for each extractor version, `extract-1`; no fairness key |

The job system never opens the audio or the result. It hands their places to a worker.

## Changing a contract

* The description and example messages of every call live in `jobline/api/` in the repository. The tests on **both** sides use the same examples, so a mismatch shows before anything is deployed.
* A message may gain fields; a receiver ignores what it doesn't know. Programs can then be updated one at a time, in any order.
* A new field in a request is optional.
* Removing a field or changing its meaning takes three steps: send both, move everyone over, remove the old one.
* A new value in a closed list, such as a job's state, takes the same care: receivers learn it first, then it is sent. Lists that will grow (an attempt's state, a problem's code) are left open in the contract.
