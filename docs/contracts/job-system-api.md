# Job system API: the clients' side

*Draft.* What a project's services (for us, *requests* and its modules) ask of the [job system](../job-system.md). Workers use the other side: [worker-protocol](worker-protocol.md). Both are HTTP and JSON described in OpenAPI 3.1; every call carries a client or worker key and a `traceparent`.

## Calls

| call | answer |
|---|---|
| **enqueue**: kind, key, input, and for placed kinds: pool, fairness key, size; optionally `force`, expiry, a holder ID | job ID and state. With a key that already exists: the same job, which the caller now also holds; if it is done, the place of its result |
| **get**: a job | state, progress, times, attempts |
| **release**: a holder no longer needs a job | the job is cancelled when no holder is left |
| **wait estimate**: a pool | the expected wait for a new job, in seconds |
| **failed**: a filter (kind, reason, pool, time) | the failed jobs |
| **rerun**: one job, or a filter; optionally another pool | the jobs put back in their queue, tries reset |

From Python the enqueue is `jobs.enqueue(tx, kind, key, input, …)` inside the caller's own database transaction; the client library's outbox and relay make the call ([consistency](../consistency.md)).

**Joining in another pool.** When a holder enqueues an existing key that is still waiting, naming another pool, the job moves to that pool if the kind's configuration allows it. quranp allows `cpu` → `gpu` only: a GPU request doesn't inherit a CPU wait.

## Events out

The job system sends each holder's project a CloudEvents 1.0 webhook, signed, whenever a job changes state: `job_changed`, with the job ID, the holders, from, to, the reason, and the place of the result when done. Events are recorded with the change and repeated until received; each has an ID.

## What quranp sends

| kind | key | input | pool and fairness |
|---|---|---|---|
| `process` | audio hash + options + minimum accepted version ([data](data.md#the-key-that-prevents-double-work)) | place of the working audio, length, options, place to write the result | `cpu` or `gpu`; fairness key = the caller's guest identity; size = seconds of audio |
| `extract` | file hash + extractor version | place of the file, the length limit | its own pool; no fairness key |

The job system never opens the audio or the result. It hands their places to a worker.

## Changing a contract

* The description and example messages of every call live in `contracts/` in the repository. The tests on **both** sides use the same examples, so a mismatch shows before anything is deployed.
* A message may gain fields; a receiver ignores what it doesn't know. Programs can then be updated one at a time, in any order.
* Removing a field or changing its meaning takes three steps: send both, move everyone over, remove the old one.
