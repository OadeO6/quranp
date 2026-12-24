# The jobs service

The most delicate service. It is our **job system** ([job-system](job-system.md)), built to be reusable in other projects ([decision 0060](../decisions/0060-reusable-job-system.md)), and run with quranp's configuration. This page describes it in quranp's words: a mode is a *pool*, a turn key is a *fairness key*, a place is a *slot*.

It keeps **all background work** as jobs ([decision 0059](../decisions/0059-all-background-work-is-jobs.md)). For processing, it holds the CPU and GPU queues and decides which job runs on which place. For background jobs such as extraction, it keeps a queue for each kind. It knows nothing about files, translations, the Quran or callers ([services](services.md)).

## What it keeps

| | |
|---|---|
| **jobs** | kind, key, state, how many tries, when the next try is due, its input and where its result goes. For processing also: mode, turn key, length of the audio |
| **attempts** | one try of a job on one place, with its last sign of life and its last progress mark |
| **places** | everything that can run one job right now: an engine process on a CPU server, or a free GPU in a Modal account |
| **events** | everything that happened ([jobs-and-events](../specs/jobs-and-events.md)) |

## Kinds of job

Every piece of background work is a job with a kind. Processing is the special one; the rest are **background jobs**.

| kind | family | run by | at once | tries | progress |
|---|---|---|---|---|---|
| `process` | processing, CPU or GPU mode | CPU agents and GPU workers | their places | below | marks, at least every ~15 s |
| `extract` | standard | background workers, Python, on our server | a few per worker | 3, waiting longer each time | none: it takes seconds |
| later: telling a caller, e-mail, push notifications, … | standard | background workers | per kind | per kind | none |

E-mail and push notifications are simple. A provider does the hard part: Amazon SES, Postmark or Resend for e-mail, and Firebase Cloud Messaging for Android and iPhone. Our job only calls the provider's API, and tries again later if the call fails. They mostly belong to the business backend: the processing system tells it that a request is done, and the backend decides whether to notify the user.

**What a kind declares:** its family, which workers serve it, how many may run at once, its time limit, how many tries with what wait between them, and whether it reports progress. Adding a kind means declaring it and running a worker that serves it. Nothing else changes, and optionally an **expiry**: a job not started by then is dropped, which suits notifications that are pointless when late.

**How background jobs are handed out.** A background worker asks like any worker, naming the kinds it serves ([worker protocol](../specs/worker-protocol.md)). It gets the oldest job of those kinds whose time has come; the database makes sure only one worker gets it. There are no turns or moves, and the placer isn't involved. A failed try waits before the next one, longer each time. After the last try the job fails with its reason, and an alert is sent.

**The same key rule holds.** An `extract` job's key is the file hash plus the extractor version, so a file is never extracted twice. A `process` job's key is in [data](../specs/data.md).

**Where background workers run:** on our always-on server beside the services, never on a CPU server that processes, because the engine uses all of that server's CPU ([hosting](hosting.md)).

## One placer at a time

Only one part of the service hands out processing jobs, and it hands them out one after another ([decision 0055](../decisions/0055-one-placer.md)). It runs whenever something changes: a job arrives, a place asks for work, an attempt ends, or a timer fires.

* **Fair turns and the move limit are exact**, because no two placers can disagree about whose turn it is.
* **There are no races to protect against**, which is where queue systems usually go wrong.
* **It is fast enough:** one decision takes a few milliseconds, and we expect at most a few jobs per second.
* **If the service restarts or moves,** a spare takes over. Only one can hold the database lock at a time.

## How the next processing job for a free place is chosen

1. **Kind:** a CPU place gets CPU jobs, a GPU place GPU jobs, and a place for moved jobs gets CPU jobs that the move rules allow ([cpu-to-gpu-moves](cpu-to-gpu-moves.md)).
2. **Fit:** the place runs the current engine build ([releases](releases.md)) and can take a recording of this length.
3. **Turn:** among turn keys with waiting jobs, the key served longest ago goes first. A job without a key is its own key, which gives first come, first served.
4. **Within a key:** the oldest job.

## GPU workers

A **GPU worker** works like a CPU agent, but runs on our side ([decision 0057](../decisions/0057-gpu-workers-on-our-side.md)):

* there is one for each Modal account, beside our services;
* it asks the *jobs* service for work, and its places are the account's GPUs, one job per container for now ([decision 0058](../decisions/0058-one-job-per-gpu-container.md));
* for each job it makes **one Modal call** and follows it to the end.

**On Modal there is only processing.** A call receives a link to the audio and the options, processes, and returns the result. Along the way it drops its progress marks into Modal's own queue, and the worker reads them from there. The container never contacts our services, holds no key to them, and decides nothing.

| | where |
|---|---|
| asking for work, choosing an account | our side |
| starting the call, saving its ID | the GPU worker |
| progress and signs of life | the worker, from Modal's queue |
| noticing a hang, cancelling | the worker cancels the call ([F22](../context/facts.md)) |
| credit, limits, health of the account | the worker |
| processing, nothing else | Modal |

**Why this is safe for credit.** Each call ends with its job. A call also has a time limit fitted to its recording: at least 5 minutes, and more for long recordings, as the engine does today. So a mistake on our side costs one job at most, never a container left running. When there is no work, nothing runs on Modal ([decision 0007](../decisions/0007-nothing-kept-warm.md)).

**Running containers first** ([decision 0008](../decisions/0008-use-running-containers-first.md)). Inside one account, Modal sends a call to a container that is still running. Across accounts, each worker tells the *jobs* service whether its account had a call in the last few seconds, and so probably still has a container up. A GPU job goes to such an account first. If that guess is wrong, the cost is one cold start, about 7 s. **We accept this for now and will come back to it** ([later](../later.md#engineering-choices-to-revisit)).

**If the worker restarts,** it finds its running calls again through their saved IDs, and their progress in Modal's queue, which keeps items for a day (F38). If it dies in the moment between starting a call and saving its ID, that one call runs without anyone following it. Its job is given out again, and the cost is one job's worth of GPU time. This is rare, and much simpler than preventing it.

## Time limits

| | limit |
|---|---|
| given to a place → it starts | 30 s |
| sign of life from an agent or a GPU worker | every 10 s; lost after 30 s without one |
| progress mark | stuck after 2 min without one ([engine-running](engine-running.md)); on GPU the first mark may take up to 3 min, because the container can be starting cold |
| asked to stop → stopped | 30 s; then the process is ended, or the Modal call cancelled |
| one Modal call | at least 5 min, more for long recordings; then Modal ends it |

All of these are in [settings](../specs/settings.md).

## Tries

For processing jobs (background jobs are above):

* A job lost with its machine is tried again, and this doesn't count against it the first time.
* A job that fails or hangs on its own is tried once more elsewhere. The second time, it fails with its reason and an alert is sent ([failures](failures.md)).

## How it is built

The job system's own page has the details ([job-system](job-system.md#how-it-is-built-the-way-established-systems-do-it)): Postgres as the source of truth, laid out the way proven Postgres queues are, and a broker (NATS JetStream) only for kinds that will need high throughput. For quranp today:

| need | how |
|---|---|
| the same key is never two jobs | a unique index on the key |
| two workers never get the same job | the claim uses `FOR UPDATE SKIP LOCKED` on small tables of waiting jobs |
| only one placer, one active server | a Postgres advisory lock; a spare waits for it |
| a waiting worker hears of new work at once | its `ask` is held open (long polling), and the active server wakes it in its own memory. No `LISTEN/NOTIFY` |
| a try later | the job's `next try at` time; a failed try sets it further ahead each time |
| a lost worker | its jobs go back to waiting after missed signs of life (the timer below) |
| transport | `postgres` for `process` and `extract`; no broker is running yet |

The service is Go (HTTP and JSON, a Postgres driver). Workers speak to it only over HTTP ([worker protocol](../specs/worker-protocol.md)), so they can be written in any language.

## When the service itself restarts

Everything is in its database. Running engines go on working, keep their results, and repeat their reports until the service answers. Only giving out new work pauses.
