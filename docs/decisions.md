# Decisions in force

One line per decision, with its main reason. The full record of each (the situation, every reason, the options turned down, what it costs, what would change our mind) is in [`origin-docs/decisions/`](../origin-docs/decisions/README.md): follow the number. Where a line here and the full record differ, **this line wins**: later decisions refined some of them.

**Owner** decisions are changed only by the owner. **Engineering** decisions can be changed by whoever does the engineering, with a written reason. New decisions continue from 0083 and get a line here; a full write-up in `decisions/` only when one is hard to reverse and would surprise a reader.

## Scope and way of working

| # | decision | why | by |
|---|---|---|---|
| [0039](../origin-docs/decisions/0039-focus-request-to-result.md) | For now: everything between a request and its result, and nothing else. Accounts, plans, payments and limits come later | this part has to be solid before anything is built on it, and can be tested alone | owner |
| [0013](../origin-docs/decisions/0013-front-end-out-of-scope.md) | The front end is not our concern; we return the result. Putting captions into a video belongs to it | each side can change without the other | owner |
| [0014](../origin-docs/decisions/0014-social-platform-in-mind-only.md) | Keep the social platform in mind, but don't design it | designing it now would be guessing; ignoring it could force a rebuild | owner |
| [0003](../origin-docs/decisions/0003-new-repository.md) | The product lives in `~/quranp`, and engine work moves there | one home for the engine, no two copies drifting apart | owner |
| [0053](../origin-docs/decisions/0053-one-repository.md) | One repository, strict borders, checked automatically | a contract and both its sides change together | engineering |
| [0015](../origin-docs/decisions/0015-living-docs.md) | Write everything down, linked, open to challenge | the reasons behind a decision are the hardest thing to recover later | owner |
| 0074 | **The design is a deliberate, evolving baseline.** Any justifiable change is welcome as development goes on: it rests on evidence, is written down with its reason, and changes code, docs and this list together ([what counts](README.md#how-these-docs-are-kept)) (2026-12-24) | in software a lot changes along the way; the plan must not lower the quality of what we build, and written changes keep it deliberate instead of drifting | owner |
| 0066 | `docs/` is the main source of truth, short, each fact in one place; `origin-docs/` keeps the full record and stays a source of truth beneath it, unedited (2026-12-23, [note](notes/2026-12-23-new-docs.md)) | 124 files with rules repeated in up to 17 places kept going stale | owner |

## The three systems

| # | decision | why | by |
|---|---|---|---|
| [0063](../origin-docs/decisions/0063-three-systems.md) | Three systems: quranp's *requests* service (with *files* and *translations* as modules), the job system, the processor. (Its "only our business backend calls the API" is replaced by 0067) | the borders that matter stay hard; three small Python services inside quranp cost calls and outboxes for nothing | owner |
| 0067 | **The requests service is the main backend for now.** The front end, and later outside clients, talk to it directly. Business logic (accounts, plans, payments) is added to it when designed, and split into a service of its own only when building the full app shows the need (2026-12-23, [note](notes/2026-12-23-main-backend-and-uploads.md)) | one backend less to build and run; splitting later is a known path, since modules already keep their own tables | owner |
| 0068 | **Uploads go straight from the client to object storage** through a signed link we make for one object (the main path), or through the API, streamed to storage, for small files and server clients. A file counts only after the client confirms it and we check it | big videos never pass through our server; resumable part by part on mobile networks; the client can't choose where it writes | owner (paths), engineering (how) |
| 0069 | **Who is calling:** each app install gets a guest identity from the backend; its token scopes what a user sees, carries the rate limits, and **is the turn key, set by us**, never sent by the client. Calls across all users (the full failed list, rerunning many) need an operator key | a public API needs an identity for turns, privacy and limits before accounts exist; a client choosing its own turn key could take extra turns | engineering |
| 0071 | **The repository's layout and tools** ([repository](repository.md)): `backend/`, `jobline/`, `processor/` as the three systems, `engine/` shared at the top, `contracts/` for what they exchange, `config/` for settings; one uv workspace (Python 3.12) and one Go module; Jobline's API and the job payloads written first and generated into both languages, the public API produced by FastAPI and committed; SeaweedFS as local storage (2026-12-24) | borders become folders that machines can check; Jobline can leave unchanged; contracts can't silently drift; MinIO's free edition is no longer published | engineering |
| 0073 | **Inside the backend:** every module is a service (owns the transaction, one unit of work per operation), plain rules, a store that never commits (the repository pattern with a light unit of work, [rules](repository.md#database-access-stores-and-a-light-unit-of-work)), and its tables; every way in (HTTP, Jobline's events, the catching-up loop) goes through the services. Also: `tests/` for tests across systems, `dev/` apart from `deploy/`, folders made only when their first code lands, and a rule may be broken when the exception is written down here (2026-12-24, taken after reviewing another project's plan) | transactional enqueue needs the service to own the transaction; rules testable without a database; nothing scaffolded ahead of need. Abstractions sit at the borders where things change, get swapped or need fakes ([where](repository.md#where-we-abstract-and-where-we-dont)) | engineering |
| 0075 | **`Idempotency-Key` is built in milestone 1, once, as a piece of the backend platform** ([how](contracts/api.md#asking-twice)): each caller and key keeps the first answer for 24 hours, saved in the same transaction as the change; a repeat gets that same answer, and the same key with another body is refused. The kept answer is encrypted with a key derived from the `Idempotency-Key`, of which we store only the hash, because one of these answers is a guest's token. Used on `POST /v1/guests`, `POST /v1/files`, `POST /v1/files/{id}/complete` and the `echo` call. It widens the milestone, which didn't list it (2026-12-24) | safe repeats are one of the guarantees we are judged on; adding it once under every route is cheaper than fitting it to each route later | engineering |
| [0047](../origin-docs/decisions/0047-modular-services.md) | Separate systems with clear jobs, each in the language that suits it | each can be changed, replaced or scaled alone | owner |
| [0016](../origin-docs/decisions/0016-knowledge-points-one-way.md) | Each part knows only the parts below it: business logic knows users, the job system jobs and workers, a worker engine processes, the engine audio | each part can be tested and replaced alone | engineering |
| [0043](../origin-docs/decisions/0043-fastapi-thin-layer.md) | Python with FastAPI for *requests* | small interface; describes itself in OpenAPI for other languages | engineering |
| [0042](../origin-docs/decisions/0042-ask-or-be-told.md) | A caller can always ask. Since 0067 the app asks (polling, with a hint when to ask next); webhooks, repeated until received, are for server clients later; push notifications and a live stream come later | asking always works, even after a long interruption, and a phone can't receive webhooks | engineering |
| [0045](../origin-docs/decisions/0045-our-own-ids.md) | Everything has our own ID; names and titles are the client's | names change and repeat; what we don't store we don't have to protect | owner |
| [0034](../origin-docs/decisions/0034-our-own-result-format.md) | Callers get our own result format with its own version; fields are only added within a version | the engine can change without breaking an app in use | engineering |

## The job system

| # | decision | why | by |
|---|---|---|---|
| [0060](../origin-docs/decisions/0060-reusable-job-system.md) | We build our own job system, Jobline, reusable by other projects unchanged; no Hatchet | the hard part is written once and serves every later project; it already knew nothing of our domain | owner (aim), engineering (how) |
| 0076 | **In Jobline the holder makes an enqueue safe to repeat**, instead of an `Idempotency-Key` header. Every enqueue names its holder; a holder that already asked for this kind and key gets the job it got then, whatever became of it, also after it let go. A rerun names the moment up to which failures count, so a repeat doesn't rerun a job that failed again. There is no `force` in Jobline: whoever wants a second job on purpose gives it a key of its own (2026-12-24) | the job key alone isn't enough: when an answer is lost and the job has failed by the time the relay repeats the call, the key would start a second run. The holder was in the design already, so no second mechanism is needed | engineering |
| 0077 | **An attempt belongs to one worker until it is over**, and only then may the job be given out again. Over means: finished, or declared lost (silent, never started, or not stopped 30 s after being asked). A worker begins the work only after its `started` is answered, and a job that is stuck or over its time limit is first asked to stop. Every later call about an attempt declared lost is refused, and its result doesn't count. So a result that was stored but never reported isn't looked for: the worker repeats `finish` until it is answered, and if it died, the job runs again ([every case](contracts/worker-protocol.md#what-an-attempts-end-means)) (2026-12-24) | "never two at once" has to hold for a slow or hanging worker too, not only for a dead one; attempt numbers never repeat, so a late call can't be taken for the current one. Jobline can't look into a project's storage without knowing the project | engineering |
| 0079 | **Whoever asks for a job is always told by an event**, also when it joins a running job or the job was finished long ago (2026-12-24) | with transactional enqueue the answer to the call reaches only the relay, not the service that asked; without an event a request for audio we already processed would wait for ever | engineering |
| 0078 | **Jobline signs its webhooks the Standard Webhooks way** (`webhook-id`, `webhook-timestamp`, `webhook-signature`, HMAC-SHA256) (2026-12-24) | CloudEvents says nothing about signing; this is a published scheme with ready-made checkers in many languages, and its timestamp stops old messages from being replayed | engineering |
| 0080 | **Each call of a worker is one small transaction for now**; the server doesn't collect marks and signs of life in memory yet. Claims do take many jobs at once (2026-12-24) | it runs about 90 whole jobs a second on a busy 4-core machine (F41), against a peak of 35 we expect; and what is only in the database needs no care when a spare takes over. Comes back when claims slow down or load test M7 says so | engineering |
| 0081 | **A finished job moves to the history whole**, with its holders and attempts, instead of a table of attempts that grows for ever (2026-12-24) | every busy table stays as small as what is waiting or running, and one row tells the whole story of a finished job | engineering |
| 0082 | **Jobline's lock decides who works, not what is right.** The advisory lock keeps one placer and one set of timers active; that no job is given twice rests on row locks and conditions inside each transaction (2026-12-24) | a copy that lost its connection takes up to a few seconds to notice. In that time two copies may act, and nothing may break; the kill tests do exactly this | engineering |
| [0061](../origin-docs/decisions/0061-job-system-storage-and-broker.md) | Postgres as its source of truth, laid out the way proven queues are; NATS JetStream per kind only when a kind needs it | Hatchet, River, Solid Queue and PGMQ do this; our load fits Postgres with room to spare | owner (direction), engineering (how) |
| [0017](../origin-docs/decisions/0017-postgres-for-jobs-and-queues.md) | Jobs, events, workers and queues live in the job system's own database | a job's state and its place in the queue change together | engineering |
| [0059](../origin-docs/decisions/0059-all-background-work-is-jobs.md) | All background work is a job with a kind: processing jobs (placed with care) and background jobs (taken directly). Notifications too, in the same running system | one picture of all background work; tries, limits and records written once | owner (idea), engineering (how) |
| [0055](../origin-docs/decisions/0055-one-placer.md) | One placer hands out processing jobs, one after another; a spare takes over through a database lock | turns and limits are exact, no races | engineering |
| [0064](../origin-docs/decisions/0064-failed-jobs-kept-for-rerun.md) | Every failed request is kept in one list; API endpoints list them and rerun one or all, in their own mode unless the call names another. No automatic reruns. Since 0069 a user sees and reruns their own; the full list and rerunning many need the operator key | outages end in failures by design, and should be easy to recover | owner (need), engineering (how) |
| [0025](../origin-docs/decisions/0025-events-timed-locally.md) | One list of events per job; each machine sends durations, not clock times | one source for progress, times and stuck; clocks differ | engineering |
| [0010](../origin-docs/decisions/0010-every-job-trackable.md) | Every job shows its progress, its times in each place including the queue, and whether it is stuck | users need to know it is moving; we can't improve what we don't measure | owner |
| [0044](../origin-docs/decisions/0044-monitor-from-job-records.md) | Monitoring reads the job records; Grafana draws; one outside health check | no second set of numbers that could disagree | engineering |

## Queues and placing

| # | decision | why | by |
|---|---|---|---|
| [0001](../origin-docs/decisions/0001-queues-by-mode.md) | Queues split by CPU and GPU, not by free and paid | capacity is what limits us; plans are business logic | owner |
| [0040](../origin-docs/decisions/0040-caller-chooses-the-mode.md) | The caller names CPU or GPU with every request; the system never switches it | business rules change without touching the queues | owner |
| 0070 | **Until plans exist, anyone may choose GPU, within a daily GPU spending limit.** When a day's limit is used up, new and waiting GPU requests fail with `gpu_daily_limit` until midnight UTC; running jobs finish; CPU-to-GPU moves stop for the day (2026-12-23) | a fast result for everyone at about a cent a job, and a bug or abuse can't empty the credit | owner (rule), engineering (how) |
| [0062](../origin-docs/decisions/0062-no-gpu-means-a-clear-failure.md) | When no worker of the chosen mode can work (2 min grace), requests of that mode fail with `gpu_unavailable` or `cpu_unavailable`; never a silent switch. Busy means wait | keep the caller's choice or say clearly that we can't; protect the small CPU side | owner |
| [0020](../origin-docs/decisions/0020-take-turns-between-users.md) | Turn keys take turns, oldest job first within each | someone with one recording is served soon, whatever others send | engineering |
| [0065](../origin-docs/decisions/0065-no-lanes.md) | No lanes: fair turns are enough; our own batches get their own turn key | old results are redone when next asked for, so big batches are rare; fair turns already stop a batch from blocking people | owner |
| [0006](../origin-docs/decisions/0006-cpu-to-gpu-moves.md) | An overwhelmed CPU queue (5 min wait) may move jobs to a **completely idle** GPU side, at most 20 min of audio an hour; they become GPU jobs and never affect GPU jobs | shortens long waits at a small, known cost; no surprise bill | owner |
| [0021](../origin-docs/decisions/0021-moved-jobs-run-apart.md) | Moved jobs never share a container with a GPU job, have their own limit, and leave some GPUs free. While containers take one job, no separate function is needed | normal GPU jobs keep their speed | engineering |
| [0009](../origin-docs/decisions/0009-never-process-twice.md) | Audio processed before is not processed again, whichever mode did it and whoever asked, unless forced | saves money, answers at once; CPU and GPU are equally accurate (F13); results hold no personal data | owner |
| [0023](../origin-docs/decisions/0023-two-hashes.md) | Recognise audio by a file hash, then an audio hash; results are stored under the audio hash | exact repeats are cheap to catch; the audio hash catches the same sound in another file | engineering |

## The processor

| # | decision | why | by |
|---|---|---|---|
| [0002](../origin-docs/decisions/0002-own-cpu-servers-modal-gpu.md) | CPU jobs on our own servers, GPU jobs on Modal, several of each | servers are paid for already; Modal is paid only while it works | owner |
| 0072 | **CPU nodes reach Jobline over a private network (Tailscale)**; only the backend's API faces the internet, through Cloudflare (2026-12-24) | one public surface instead of two; workers' keys stay off the internet | engineering |
| [0005](../origin-docs/decisions/0005-modal-gpu-only.md) | Modal runs GPU mode only | Modal credit is for GPU speed; CPU there has nothing to offer | owner |
| [0049](../origin-docs/decisions/0049-workers-plug-in.md) | Every node and every Modal account plugs in the same way, through the worker protocol; no order of accounts | adding one is a key and a start; nothing about Modal inside the job system | owner (aim), engineering (way) |
| [0057](../origin-docs/decisions/0057-gpu-workers-on-our-side.md) | GPU workers run on our side, one per account, one Modal call per job; Modal only processes | a mistake costs one job at most; Modal holds no keys and decides nothing | owner |
| [0007](../origin-docs/decisions/0007-nothing-kept-warm.md) | No container is kept alive without work; the idle wait starts near the minimum | we can't pay for idle time; a snapshot start takes about 7 s | owner |
| [0008](../origin-docs/decisions/0008-use-running-containers-first.md) | Extra GPU work goes to a running container first | saves a cold start and a second idle wait | owner |
| [0004](../origin-docs/decisions/0004-two-jobs-at-a-time.md) | Two jobs at a time per CPU server | the best value measured (F1) | owner |
| [0058](../origin-docs/decisions/0058-one-job-per-gpu-container.md) | One job per GPU container, for now | no sharing logic on Modal; a second place would rarely be used at launch | owner |
| [0056](../origin-docs/decisions/0056-one-current-build.md) | One current engine build gets work; switching is one setting | no job runs on old code by accident; going back is one step | engineering |

## The engine

| # | decision | why | by |
|---|---|---|---|
| [0046](../origin-docs/decisions/0046-two-pieces-of-work.md) | Two pieces of work: processing (one piece, finishes or starts again) and translation from a source | it is how the engine already works (F14, F15); continuing halfway saves little | owner |
| [0012](../origin-docs/decisions/0012-rebuild-engine-cleanly.md) | Build the engine package cleanly; don't copy the experiment's structure | it limits a process to one job, hides settings, is hard to test | owner |
| [0026](../origin-docs/decisions/0026-move-engine-in-steps.md) | Move the engine in three checked steps: move, rebuild the shell, improve; captions identical after the first two | if a caption changes, we know which step did it | engineering |
| [0052](../origin-docs/decisions/0052-few-engine-settings.md) | A handful of settings at load and options per call; tuned numbers become fixed; switches go | a result is explained by its build alone | engineering |
| [0050](../origin-docs/decisions/0050-one-interface-to-the-models.md) | All models behind one small interface, the "ears" | both ways of sharing models become possible and measurable | engineering |
| [0051](../origin-docs/decisions/0051-progress-marks.md) | The engine makes a mark at least every ~15 s: progress, stopping and stuck from one mechanism | no prediction needed to notice a hang | engineering |
| [0011](../origin-docs/decisions/0011-version-zero-traceable.md) | Version 0 until launch, but every result traceable to its build | no false promise of stability; a wrong caption must be explainable | owner |
| [0024](../origin-docs/decisions/0024-build-and-two-versions.md) | Record the exact build; version processing and translation separately | a model change shows; a translation fix doesn't redo processing | engineering |

## Files

| # | decision | why | by |
|---|---|---|---|
| [0038](../origin-docs/decisions/0038-raw-video-or-audio.md) | Processing takes a raw video or an audio file; all three files of a video may be stored | works whether or not a client can separate the audio | owner |
| [0037](../origin-docs/decisions/0037-nothing-deleted-automatically.md) | Stored files are never deleted automatically; deleting on request is not designed for now | old recordings can be processed again with a better engine | owner |

## Replaced, and not to be reused

0004's GPU half (by 0058), 0018 and 0054 (by 0049 and 0057), 0019 (by 0065), 0022 (by 0046), 0027, 0028 and 0041 (by 0047), 0033 (by 0037), 0035 (by 0042), 0048 (by 0063). Numbers 0029–0032 and 0036 were business-backend proposals set aside on 2026-12-21; their ideas are in [not-now](not-now.md#business-logic). Details: [origin index](../origin-docs/decisions/README.md).
