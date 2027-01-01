# Queues: how quranp uses the job system

This page is quranp's configuration of the [job system](job-system.md), in quranp's words: a mode is a *pool*, a place is a *slot*, a turn key is a *fairness key*. It lives in `config/jobline.yaml` ([repository](repository.md#config-checks-tests-dev-deploy-tools)). Every value mentioned here is in [contracts/settings](contracts/settings.md).

## Kinds of job

| kind | family | run by | at once | tries | progress |
|---|---|---|---|---|---|
| `process` | processing, CPU or GPU mode | CPU agents and GPU workers ([processor](processor.md)) | their places | [below](#tries) | marks, at least every ~15 s |
| `extract` | background | the extract worker, on our always-on server | a few per worker | 3, waiting longer each time | none: it takes seconds |
| later: `push`, `email`, … | background | background workers of our backend | per kind | per kind | none |

**What a kind declares:** its family, its pools, its time limits, its tries and the waits between them, and whether it reports progress. How many run at once is up to the workers' places, and an expiry is given with each job. Adding a kind means declaring it and running a worker that serves it. Nothing else changes.

**Background jobs are taken directly.** A background worker asks for the kinds it serves and gets the oldest job whose time has come; the database makes sure only one worker gets it. There are no turns, no moves and no placer. A failed try waits before the next one, longer each time. After the last try the job fails with its reason, and an alert is sent.

**Background workers run on our always-on server**, never on a CPU node, because the engine uses all of a node's CPU.

## Two processing queues: CPU and GPU

Each processing job arrives with its mode chosen by the caller. The queues know nothing about free or paid users, so a particular free user's job can go to the GPU without any change here.

* **CPU:** the workers are our own servers. Two places per server.
* **GPU:** the workers are Modal accounts. Modal starts containers as needed, so this queue is normally empty and builds up only when every account is at its limit.

**When everything is busy,** the queue grows. The system never refuses a job for being busy; a caller can ask for the expected wait first and decide for itself.

## Turns

There are no lanes: every processing job in a queue is equal. **Turns go round between turn keys**, oldest job first within each key. If one person sends 50 recordings, someone who sends one afterwards waits for one turn of theirs at most, instead of being number 51.

* **The turn key is the user's guest identity** (later their account), set by *requests* on every job. A client can't send its own, so nobody gets extra turns by inventing keys ([0069](decisions.md#the-three-systems)).
* **A key waits since its last turn; a new one, since its job came** ([0083](decisions.md#queues-and-placing)). So someone new comes after those who were waiting already, and nobody waits for ever, however many new people arrive.
* A job without a key, such as an operator's test, is its own key: first come, first served.
* **A batch of our own**, such as redoing old results after an engine fix, gets its own turn key. It takes one turn at a time like any user, so a person waits at most one batch job longer.
* **The cost:** someone with 50 recordings waits longer for the last one than with plain first come, first served.

## Placing a processing job

When a place asks for work, the placer chooses:

1. **Mode:** a CPU place gets CPU jobs; a GPU place gets GPU jobs, and moved CPU jobs when the move rules allow ([below](#moving-cpu-jobs-to-the-gpu)).
2. **Fit:** the place runs the current engine build ([processor](processor.md#releasing-a-new-engine-build)) and can take a recording of this length (enough memory, F11).
3. **Turn:** among turn keys with waiting jobs, the key that has waited longest for its turn goes first.
4. **Within a key:** the oldest job.

**Running containers first.** Inside one Modal account, Modal itself sends a call to a container that is still running and free. Across accounts, each GPU worker says, when it asks, whether its account had a call in the last few seconds and so probably still has a container up; such accounts get GPU jobs first. When the guess is wrong, a job waits about 7 s for a cold start (F6). Accepted for now ([not-now](not-now.md#choices-to-revisit)).

## If no worker of a mode can work

Requests of that mode **fail with a clear error**: `gpu_unavailable` or `cpu_unavailable`.

* "Can't work" means no usable worker of that mode for longer than a grace period (2 min to start). A usable worker is alive, runs the right build, and takes a recording of this length (in pools that look at sizes, which `extract` doesn't); one that is busy is usable. So a recording too long for every worker of its mode fails too, instead of waiting for ever. After a restart of Jobline the period begins anew, because until then no worker could be heard.
* **Not covered yet:** a worker that is alive but takes nothing, because its Modal account is paused or out of credit, or a CPU node is short of memory. Jobline can't see that; the worker protocol has no word for it. Open for the GPU milestone.
* Jobs already waiting in that mode fail with the same reason; jobs already running carry on.
* When all workers are merely **busy**, jobs wait as usual.
* **Nobody's request suffers for somebody else's choice** ([0089](decisions.md#the-job-system)): whoever asked for a mode that can't work fails, and only they. A GPU request for audio that already waits for the CPU doesn't take that job along: it fails alone, and the CPU job stays where it is. Jobline remembers for each holder which pool it asked for, and settles a waiting job by one rule. Whoever asked for a pool that can't work fails, and hears about that pool. If others are left, the job waits where one of them asked for it: when the last who wanted it on the GPU cancels, it goes back to the CPU. While somebody still wants it where it waits, it moves to another pool only when that has a worker for it, and leaves one whose workers have gone, without waiting for the grace period, if somebody asked for another that has one. The same choice is made when a job comes back from a worker, because its holders may have changed while it was there.
* **A request never switches mode by itself.** The caller decides whether to rerun later or send it in the other mode. The one exception is the owner's limited CPU-to-GPU moves below.
* Failed requests are kept for rerun ([requests](requests.md#failed-requests-and-reruns)).

The reason: the caller chose the mode, and the system should keep that promise or say clearly that it can't. Quietly running GPU work on CPU would hand a user a result many times slower without them knowing why, and a burst of GPU work falling onto the much smaller CPU side would slow down every CPU user too.

## The daily GPU spending limit

Until plans exist, anyone may choose GPU, within a limit on what all Modal accounts together may spend in a day ([0070](decisions.md#queues-and-placing)); $2 to start ([settings](contracts/settings.md)).

* **Counted from what each call cost.** Each GPU worker reports the cost of every call it ran (container seconds, start-up and idle wait included, at the account's price), which it already counts for the account's credit ([processor](processor.md#looking-after-an-account)).
* **When the day's limit is used up,** new and waiting GPU requests fail with `gpu_daily_limit`, and are kept for rerun like any failed request. Jobs already running finish, so a day can go over by at most what was running at that moment.
* **CPU-to-GPU moves stop** for the rest of the day; those jobs simply stay on the CPU.
* **A new day starts at midnight UTC.** `GET /v1/capacity` says when the GPU is closed for the day, so the app can offer CPU before the user sends anything.
* In the job system this is a general **pool budget**: a spending limit per pool per time window, from costs the workers report ([job-system](job-system.md#its-concepts)).

## Moving CPU jobs to the GPU

When too many jobs wait for the CPU servers and the GPU side has nothing to do, a few may move across. The owner set the rule.

**A job moves only if all three are true:**

1. **The CPU queue is overwhelmed:** a job joining it now would wait longer than a set limit (5 min). This looks ahead at the work in the queue, so it reacts before people have already waited that long.
2. **The GPU side is completely idle:** no GPU job waiting **or running** (owner, confirmed 2026-12-23).
3. **The limit is not used up:** at most 20 minutes of audio moved in any 60 minutes, and the day's GPU spending limit not reached.

* A moved job **becomes a GPU job**. Nothing ever runs in CPU mode on Modal. The result will record that it was moved; the field comes with the moves.
* **The ones next in line move**, because a job at the front holds up everyone behind it. A recording longer than 20 minutes can never move.
* **Normal GPU jobs stay unaffected.** A moved job never shares a container with a GPU job (true by itself while each container takes one job). Moved jobs never take the last GPUs of an account: some are always left free. An account can be allowed to take moved jobs or not.
* **The cost:** with the limit fully used, about 80 s of container time an hour, about 3 cents (*estimate*).
* If the limit is used up day after day, the real problem is too few CPU servers.

## Lost, stuck, and finished but not reported

| | what it looks like | what happens |
|---|---|---|
| **lost** | the worker stopped sending signs of life | the job goes back to the front of its queue for another place; the silent worker gets no new work until it reports again |
| **stuck** | signs of life arrive, but no progress mark for 2 min | record where the code hangs, ask the worker to stop it (it ends the engine process or cancels the Modal call), and once it has stopped, or after 30 s, try once more elsewhere. Stuck twice: the job fails and we are alerted |
| **finished, not reported** | the result is in storage but `finish` never came | a worker repeats `finish` until it is answered. If it died before, it is a lost worker: the job runs again, and the next attempt writes to a place of its own |
| **queue not moving** | the oldest waiting job is too old, or no worker is alive | alert |

The job system checks these every few seconds. A healthy engine is never silent for two minutes, however long the recording ([engine](engine.md#progress-marks)).

## Time limits

| | limit |
|---|---|
| given to a place → it starts | 30 s |
| sign of life from a worker | every 10 s; lost after 30 s without one |
| first progress mark after the start | 30 s on CPU; 3 min on GPU, because the container may be starting cold |
| progress mark | stuck after 2 min without one |
| asked to stop → stopped | 30 s; then the process is ended, or the Modal call cancelled |
| one Modal call | at least 5 min, plus about a third of the recording's length; then Modal ends it |
| one processing job in all | 4 h, against one that makes marks for ever |
| one `extract` job | 3 min |

## Tries

**Processing jobs:**

* A job lost with its machine is tried again, and this doesn't count against it the first time.
* A job that fails or hangs on its own is tried once more elsewhere. The second time it fails with its reason, and an alert is sent.
* Out of memory: tried once more on a machine with more memory.
* Unusable audio or a recording too long never reaches the queue: *files* refuses it first.

A recording that breaks the engine twice is set aside, so it can't take down one machine after another.

**Background jobs:** per kind; `extract` gets 3 tries, waiting 10 s, then 1 min.
