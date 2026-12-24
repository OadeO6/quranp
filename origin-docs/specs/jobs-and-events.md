# Jobs and events

*Draft.* The reasoning is in [orchestration](../design/orchestration.md) and [progress-and-timing](../design/progress-and-timing.md).

## States of a request

| state | means |
|---|---|
| `received` | accepted; the audio is being extracted and identified (an `extract` job) |
| `queued` | waiting in the CPU or GPU queue |
| `processing` | a worker has it |
| `translating` | adding the text of the source |
| `done` | the result is ready |
| `failed` | gave up, with a reason; no result. Kept in the list of failed requests until it is rerun, and then it goes through `received` and on as usual ([0064](../decisions/0064-failed-jobs-kept-for-rerun.md)) |
| `cancelled` | stopped on request |

A request for audio we already processed goes from `received` straight to `translating`.

## States of a job

`waiting` → `given` to a worker → `running` → `done`, `failed` or `cancelled`. From `given` and `running` it can return to `waiting` when its worker is lost. It then starts from the beginning.

The same states hold for every kind of job ([decision 0059](../decisions/0059-all-background-work-is-jobs.md)). A background job that failed a try goes back to `waiting` with the time of its next try.

## Events

Every event has: request or job, attempt, number within the attempt, kind, the time we received it, and data. One that arrives twice is stored once.

| kind | from | data |
|---|---|---|
| `state_changed` | services | from, to, reason |
| `joined` | jobs | another request now waits for this job |
| `reused` | jobs | the earlier result that was found |
| `moved_to_gpu` | jobs | expected wait at that moment |
| `pool_unavailable` | jobs | no worker of a pool has been usable for longer than the grace period; its waiting jobs fail ([0062](../decisions/0062-no-gpu-means-a-clear-failure.md)) |
| `alive` | worker | free memory, places used, CPU time taken away (only the latest is kept) |
| `progress` | worker | what it is doing, done, total, seconds spent on the previous part (measured there) |
| `stuck` | jobs | what it was doing, since when there was no mark, where the code was hanging |

What a worker can be doing: `fetching`, `listening`, `repairing`, `placing_captions`, `storing`. These are labels for progress and timing. A job can't be continued from one of them.

## The time record, one per finished request

| field | from → to |
|---|---|
| `identify_s` | received → audio known (the `extract` job, or nothing when the file was seen before) |
| `queue_s` | queued → given to a worker |
| `start_s` | given → checked in (a cold container shows up here) |
| one per part of processing | measured by the worker |
| `translate_s` | text of the source |
| `lost_s` | spent on attempts that failed |
| `total_s` | received → done |

With it: audio length, mode asked for, mode used, worker, attempts, build, and whether an earlier result was used.
