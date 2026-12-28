# Consistency: writing to two places

**The problem.** One action often has to change two things: our database *and* another system, object storage, a broker or a provider. They can't share a transaction. If the first succeeds and the second fails, or the process dies in between, the two disagree: a request waits for a job that was never created, a job is done but nobody hears of it, an e-mail is recorded as sent when it wasn't.

## Four rules

**1. One transaction, with an outbox.** A service never writes to its database and then calls someone else as a separate step. It writes the change *and* a row in an outbox table in one transaction. A sender delivers the rows afterwards, repeating until each is received. If the change is saved, its message will go out; if not, no message exists.

* **For jobs, nobody writes this by hand.** The job system's client library does it: `jobs.enqueue(tx, …)` inside the service's own transaction ([job-system](job-system.md#what-is-delivered)). In the backend, the service that handles an operation owns that transaction, so the request's change and its job are one unit of work ([repository](repository.md#backend-the-main-backend)).
* **The job system's own events** come out of its built-in outbox.
* **A hand-written outbox** (`to_send`) is needed only for events that don't go through the job system: later, *requests*' webhooks to outside clients. The front end asks instead of being told, so it needs none.

**2. Every receiver is idempotent.** Delivery repeats, so receiving twice must do no harm.

* Jobs have keys and holders: the same key is the same job, and the same holder asking again changes nothing.
* Events have IDs and are stored once.
* API calls carry an `Idempotency-Key`.

Rules 1 and 2 together give "exactly once" in effect: "at least once", plus "the second time changes nothing".

**3. Large files first, then the pointer.** A worker uploads its result to object storage first, under a path that includes the attempt (`processed/{job}/{attempt}`), and only then reports it. The database row is the truth.

* A file without a row is an orphan, and harmless: it is never read.
* A row without its file can't happen, because the file was written first.
* Two attempts can't overwrite each other.
* Orphans are listed for a person to remove, since nothing is deleted automatically.

**4. Outside systems that can't safely be asked twice.** Record the intent first. Pass a key wherever the outside system accepts one. Where it doesn't, keep the worst case to one bounded duplicate, and make it visible.

## Where each place stands

| action | writes to | how it stays consistent |
|---|---|---|
| a request is accepted and its job asked for | *requests*' database + the job system | rule 1 through transactional enqueue; rule 2 in the job system (job key and holder, [0076](decisions.md#the-job-system)) |
| *files* asks for an `extract` job | the same | the same |
| a request is cancelled and lets go of its job, or is rerun | the same | the same: a release goes through the outbox like an enqueue, and a rerun is an enqueue ([0091](decisions.md#the-job-system)) |
| a request changes state, its file is recorded, its translation saved | *requests*' database only | one ordinary transaction: the modules share the database |
| a job changes state and *requests* must hear | the job system's database + *requests* | the job system's built-in outbox; rule 2 in *requests* (event IDs) |
| a front end uploads straight to storage, then confirms | object storage + *files*' tables | rule 3: the object is written first; *files* marks the file `uploaded` only after checking it. A confirmation that never comes leaves a `registered` file, which harms nothing |
| (later) *requests* sends webhooks to an outside client | *requests*' database + the client | rule 1 with `to_send`; the client stores event IDs once, and can always ask instead |
| a worker finishes | object storage + the job system | rule 3, then `finish`, repeated until answered (rule 2: by attempt) |
| the extract worker makes the working audio | object storage + the job system | rule 3; the path is the audio hash, so writing it again is harmless |
| a job of a `broker` kind | the job system's database + NATS JetStream | rule 1; the job's ID is the message ID, and JetStream drops a repeat within its duplicate window; workers check the key (rule 2) |
| the GPU worker starts a Modal call | Modal + the job system | rule 4: the attempt is recorded first, the call's ID saved right after it starts. If the worker dies in between, one call runs unfollowed and the job is given out again. Worst case: one job's GPU time |
| a notification is sent | the provider + the job system | rule 4: the job key is passed to providers that accept an idempotency key; otherwise, rarely, one duplicate |
| a front end asks for processing and its connection drops | the phone + our API | the `Idempotency-Key` header lets it repeat the call safely: the same answer, no second request |
