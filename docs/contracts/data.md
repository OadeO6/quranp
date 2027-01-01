# Data

*Draft.* *Requests* and the job system each have their own database, and neither reads the other's. Inside *requests*, each module has its own schema and uses the others only through their functions. All IDs are ours; there are no names, titles or personal details anywhere.

## The requests database

The layout itself is code: the migrations in `backend/requests/migrations/`. Tables marked "later" aren't built yet.

| schema | table | one row per | main contents |
|---|---|---|---|
| guests | `guest` | app install | our ID (the turn key), token hash, created; later the limits used today |
| | `operator_key` | operator | name, key hash, withdrawn or not |
| files | `video` | video | our ID, guest (empty for an operator's own) |
| | `file` | stored file | our ID, video, kind, place, declared size and type, state (`registered`, `uploaded`), the tag storage gave its content when it was confirmed; for an upload in parts, storage's ID of it and the size of a part; once it was read, its file hash, its audio and what is wrong with it |
| | `audio` | distinct sound | audio hash, length, place of the working audio, extractor version |
| diagnostics | `echo` | echo asked for | what to say, who asked, its job's state, attempts, what came back |
| platform | `kept_answer` | call made with an `Idempotency-Key`, for 24 hours | the caller, hash of the key, the call, hash of the body, status, the answer encrypted ([asking twice](api.md#asking-twice)) |
| | `received_event` | event of Jobline that has had its effect, for 30 days | its ID, when; written with what the event caused, so a repeat changes nothing |
| public | `job_outbox` | call not yet delivered to the job system: asking for a job, or letting go of one | the call, whose job it is about (so that what one holder says about one job arrives in its order), its trace, tries and the next try; owned by the Jobline client library, created by our migrations ([job-system](../job-system.md#what-is-delivered)) |
| requests | `request` | thing asked for | guest, file, mode, sources, options, state, failure reason, the job it waits for (kind, key, ID, number of its last news), its processing, the request it reruns, who reran it and as which |
| | `request_event` | thing that happened to a request | kind, time, data |
| | `processing` | finished processing job | Jobline's ID of the job, place of the result, build, processing version, mode, and how long its parts took. Requests share it, and it is what callers know as `result` |
| | `discarded_job` | finished job whose result nobody can use | kind, key, when |
| | `time_record` | request that is done | the seconds spent in each place ([events](events.md#the-time-record)) |
| | `to_send` (later) | webhook for an outside client not yet delivered | written in the same transaction as the change it reports |
| translations | `translation` | processing, source and translation version | the texts, one for each caption, and the source's language, edition, translator and credit line. The sources themselves come from the engine's bundle and have no table |

## The job system database

Nothing else runs on it ([job-system](../job-system.md#how-it-is-built-the-way-established-systems-do-it)).

The layout itself is code: the numbered migrations in `jobline/server/internal/store/migrations/`.

| table | one row per | main contents |
|---|---|---|
| `job_active` | job waiting or running; small | kind, **key** (unique with the kind), state, pool, fairness key, size, input, trace, expiry, tries, next try at, the present attempt with its times and last mark, whether it was asked to stop |
| `job_holder` | active job and holder | since when it needs the job, the pool it asked for, and when it let go; kept, so that a late repeat of its enqueue is recognised. Also where the job waits, its kind and its size, as the job's own row says them: so those who want a job elsewhere are found without a look at every job |
| `job_attempt` | try of an active job | worker, state, times, failure |
| `job_history` | finished job, whole; partitioned by month | the same, with its end state, result or failure, holders and attempts. A finished job leaves the three tables above |
| `job_history_holder` | holder who asked for a job after it was done; partitioned by month | kept apart, because a result that is reused often has many |
| `job_event` | thing that happened; partitioned by month | job, attempt, kind, time, data |
| `worker_session` | start of a worker program | the worker's name, what it serves, build, places, last seen, live, lost or gone |
| `credential` | client or worker | name, role, hash of its key, withdrawn or not |
| `outbox` | event not yet delivered | written with the change it reports |
| `turn` | fairness key of a placed pool | when it was last served |
| `turn_waiting` | turn with a job in line, in any pool; kept by the database itself | since when it waits, its oldest job, and the size of its smallest, by which a worker that refuses large jobs finds its next one ([0102](../decisions.md#the-job-system)) |
| `turn_changed` | turn whose line a transaction has changed; only while that lasts | nobody else ever sees a row of it |
| later: `overflow_budget`, `pool_spend` | moved job; pool and day | come by migration with the CPU-to-GPU moves and the daily limit |

Row IDs on busy tables are growing numbers; public IDs are separate.

## The key that prevents double work

A **processing job's key** is the audio hash, the options that change processing (`waqf`), and the minimum accepted processing version. **The same key gives the same job**, waiting, running or finished long ago, on CPU or GPU. The database allows only one, so two requests in the same instant can't start two. `force` makes a new job on purpose, with a key of its own. So does a result that nobody can use: `again=1` is added to the key, for an `extract` job too ([0099](../decisions.md#the-three-systems)).

This is why reuse and joining a running job work with one mechanism. Repeating a call safely needs the holder too ([0076](../decisions.md#the-job-system)).

An **`extract` job's key** is our file ID, the tag storage gave the content when it was confirmed, and the extractor version ([0090](../decisions.md#the-three-systems)), so a file is never extracted twice. It can't be the file hash: files go straight to storage, and the extract worker is the first to read one. The worker returns that hash with its result.
