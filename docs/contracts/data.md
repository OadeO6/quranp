# Data

*Draft.* *Requests* and the job system each have their own database, and neither reads the other's. Inside *requests*, each module has its own schema and uses the others only through their functions. All IDs are ours; there are no names, titles or personal details anywhere.

## The requests database

| schema | table | one row per | main contents |
|---|---|---|---|
| requests | `guest` | app install | our ID (the turn key), token hash, created, last seen, limits used today |
| | `operator_key` | operator key | name, key hash, allowed or not |
| | `request` | thing asked for | guest, file or video, mode asked, mode used, sources, options, state, failure reason, job ID, the request it reruns, who reran it |
| | `request_event` | thing that happened to a request | kind, time, data; job events received are stored once, by their ID |
| | `time_record` | finished request | the seconds spent in each place ([events](events.md#the-time-record)) |
| | `to_send` | (later) webhook for an outside client not yet delivered | written in the same transaction as the change it reports |
| files | `video` | video | our ID, guest |
| | `file` | stored file | our ID, video, guest, kind, place, declared size, type, state (`registered`, `uploaded`), multipart upload ID, file hash, audio |
| | `audio` | distinct sound | audio hash, length, place of the working audio, extractor version |
| translations | `source` | source | language, status, credit line |
| | `translation` | processing result and source | translation version, place |
| platform | `kept_answer` | call made with an `Idempotency-Key`, for 24 hours | the caller, hash of the key, the call, hash of the body, status, the answer encrypted ([asking twice](api.md#asking-twice)) |
| (job client library) | `job_outbox` | job not yet delivered to the job system | owned and created by the library ([job-system](../job-system.md#what-is-delivered)) |

## The job system database

Nothing else runs on it ([job-system](../job-system.md#how-it-is-built-the-way-established-systems-do-it)).

The layout itself is code: the numbered migrations in `jobline/server/internal/store/migrations/`.

| table | one row per | main contents |
|---|---|---|
| `job_active` | job waiting or running; small | kind, **key** (unique with the kind), state, pool, fairness key, size, input, trace, expiry, tries, next try at, the present attempt with its times and last mark, whether it was asked to stop |
| `job_holder` | active job and holder | since when it needs the job, and when it let go; kept, so that a late repeat of its enqueue is recognised |
| `job_attempt` | try of an active job | worker, state, times, failure |
| `job_history` | finished job, whole; partitioned by month | the same, with its end state, result or failure, holders and attempts. A finished job leaves the three tables above |
| `job_history_holder` | holder who asked for a job after it was done; partitioned by month | kept apart, because a result that is reused often has many |
| `job_event` | thing that happened; partitioned by month | job, attempt, kind, time, data |
| `worker_session` | start of a worker program | the worker's name, what it serves, build, places, last seen, live, lost or gone |
| `credential` | client or worker | name, role, hash of its key, withdrawn or not |
| `outbox` | event not yet delivered | written with the change it reports |
| `turn` | fairness key of a placed pool | when it was last served |
| later: `overflow_budget`, `pool_spend` | moved job; pool and day | come by migration with the CPU-to-GPU moves and the daily limit |

Row IDs on busy tables are growing numbers; public IDs are separate.

## The key that prevents double work

A **processing job's key** is the audio hash, the options that change processing (`waqf`), and the minimum accepted processing version. **The same key gives the same job**, waiting, running or finished long ago, on CPU or GPU. The database allows only one, so two requests in the same instant can't start two. `force` makes a new job on purpose, with a key of its own.

This is why reuse and joining a running job work with one mechanism. Repeating a call safely needs the holder too ([0076](../decisions.md#the-job-system)).

An **`extract` job's key** is the file hash plus the extractor version, so a file is never extracted twice.
