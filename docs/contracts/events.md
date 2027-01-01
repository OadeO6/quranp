# States and events

*Draft.* Why: [architecture](../architecture.md#from-request-to-result), [queues](../queues.md).

## States of a request

| state | means |
|---|---|
| `received` | accepted; the audio is being extracted and identified (an `extract` job), or is already known |
| `queued` | waiting in the CPU or GPU queue |
| `processing` | a worker has it |
| `translating` | adding the text of each source |
| `done` | the result is ready |
| `failed` | gave up, with a reason; no result. Kept in the list of failed requests until rerun; a rerun is a new request |
| `cancelled` | stopped on request |

A request for audio we know already begins in `queued`. If that audio is processed too, the job system says so a moment later, and it goes on to `translating`; until something was heard of its job, `poll_after` is short.

## States of a file

`registered` (we made the upload link) → `uploaded` (confirmed and checked, or streamed through the API). Only an `uploaded` file can be processed. A file never confirmed stays `registered`.

## States of a job

`waiting` → `given` to a worker → `running` → `done`, `failed` or `cancelled`. From `given` and `running` it returns to `waiting` when its worker is lost, and then starts from the beginning. A background job that failed a try goes back to `waiting` with the time of its next try. A job still waiting past its expiry is cancelled, with the reason `expired`. The same states hold for every kind.

## Events

**In *requests*** each request has a list of its own: `received`, `job` (news of the job it waits for: which, to which state, by the job system's clock, attempt, reason), `sources_added`, `done`, `failed`, `cancelled` and `rerun`.

**In the job system** every event has: job, attempt, number within the attempt, kind, the time we received it, and data. One that arrives twice is stored once.

| kind | from | data |
|---|---|---|
| `state_changed` | *requests*, job system | from, to, reason |
| `joined` | job system | another request now waits for this job |
| `reused` | job system | the earlier result that was found |
| `moved_to_gpu` | job system | the expected CPU wait at that moment |
| `pool_unavailable` | job system | the pool, and the `holders` who asked for it: it had no usable worker for longer than the grace period, or its budget is used up (with which). For them the job failed, and it goes on for others. When nobody is left the whole job fails, and that is no event of this kind but a `state_changed` to `failed` with this reason |
| `alive` | worker | free memory, places used, CPU time taken away (only the latest is kept) |
| `progress` | worker | what it is doing, done, total, seconds spent on the previous part (measured there) |
| `stuck` | job system | what it was doing, since when there was no mark, where the code was hanging |
| `rerun` | job system | who asked, and when |

What a worker can be doing: `fetching`, `listening`, `repairing`, `placing_captions`, `storing`. They come in this order, and within one the share done never goes down: callers are promised a progress that doesn't go back. These are labels for progress and timing; a job can't be continued from one of them.

## The time record

One per finished request, in *requests*:

| field | from → to |
|---|---|
| `identify_s` | received → audio known (the `extract` job, or nothing if the file was seen before) |
| `queue_s` | queued → given to a worker (timed by the job system) |
| `start_s` | given → started (a cold container shows up here) |
| one per part of processing | measured by the worker that ran it |
| `translate_s` | the text of the sources |
| `lost_s` | spent on attempts that failed |
| `total_s` | received → done |

With it: audio length, mode asked, mode used, attempts, build, and whether an earlier result was used; whether it was moved comes with the moves. The worker is in Jobline's record of the job. After news was missed and caught up on, the times are only as exact as what is known then. Never subtract one machine's clock from another's.
