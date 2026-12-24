# Writing to two places: how we avoid the dual-write problem

**The problem.** One action often has to change two things: our database *and* another service, a broker, object storage or a provider. They can't share a transaction. If the first succeeds and the second fails, or the process dies in between, the two disagree. A request then waits for a job that was never created, a job is done but nobody hears of it, or an e-mail is recorded as sent when it wasn't.

## Four rules

**1. One transaction, with an outbox.** A service never writes to its database and then calls someone else as a separate step. It writes the change *and* a row in an outbox table in one transaction. A sender delivers the rows afterwards and repeats until each is received ([data](../specs/data.md)). If the change is saved, its message will go out; if the change is not saved, no message exists.

**Nobody writes this by hand for jobs.** The job system's client library does it: `jobs.enqueue(tx, …)` inside the service's own transaction ([job-system](job-system.md#what-is-delivered)). The job system's own events also come out of its built-in outbox. An outbox written by hand is needed only for events between our own services that don't go through the job system.

**2. Every receiver is idempotent.** Delivery repeats, so receiving twice must do no harm.

* Jobs have keys: the same key is the same job.
* Events have IDs and are stored once.
* API calls carry an `Idempotency-Key`.

Rules 1 and 2 together give "exactly once" in effect, built from "at least once" plus "the second time changes nothing".

**3. Large files first, then the pointer.** A worker uploads its result to object storage first, under a path that includes the attempt (`processed/{job}/{attempt}`), and only then reports it. The database row is the truth.

* A file without a row is an orphan, and harmless: it is never read.
* A row without its file can't happen, because the file was written first.
* Two attempts can't overwrite each other ([files](files.md)).
* Orphans are listed for a person to remove, since nothing is deleted automatically ([0037](../decisions/0037-nothing-deleted-automatically.md)).

**4. Outside systems that can't be asked twice safely.** Record the intent first. Pass a key wherever the outside system accepts one. Where it doesn't, keep the worst case to one bounded duplicate and make it visible.

## Where each place in the system stands

| action | writes to | how it stays consistent |
|---|---|---|
| a request is accepted and its job asked for | requests' database + the job system | rule 1 through the job system's library (transactional enqueue), rule 2 in the job system (job key) |
| a job changes state and *requests* must hear | the job system's database + *requests* | the job system's built-in outbox, rule 2 in *requests* (event IDs) |
| a worker finishes | object storage + the job system | rule 3, then `finish`, repeated until answered (rule 2: by attempt) |
| *files* makes the working audio | object storage + files' database | rule 3; the path is the audio hash, so writing it again is harmless |
| a job for a `broker` kind ([0061](../decisions/0061-job-system-storage-and-broker.md)) | the job system's database + NATS JetStream | rule 1; the outbox sender publishes with the job's ID as the message ID, and JetStream drops a repeat within its duplicate window; workers check the key (rule 2) |
| the GPU worker starts a Modal call | Modal + the job system | rule 4: the attempt is recorded first, and the call's ID saved right after it starts. If the worker dies in between, one call runs unfollowed and the job is given out again. Worst case: one job's GPU time ([jobs-service](jobs-service.md#gpu-workers)) |
| a notification is sent | the provider + the job system | rule 4: the job key is passed to providers that accept an idempotency key. Otherwise, a worker dying after the provider accepted the message can, rarely, cause one duplicate |
| the business backend asks us for processing | its database + our API | its concern, but our API makes it safe: the `Idempotency-Key` header lets it repeat a call |

## What the proposed merge would change

If *requests*, *files* and *translations* became one service with separate modules ([challenge](../open-questions.md#challenges)), the writes between them would become one database transaction, and three of these cross-service cases would disappear.
