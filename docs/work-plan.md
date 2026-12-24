# The work: every chunk that has to be built, set up or checked

All the work the design asks for, in chunks. **There is no order here.** Which chunks to start with is chosen separately, and real development will move back and forth between them. What is worked on first is in [milestones](milestones.md). Each chunk says what it is, its main pieces, and the **checks** that say it is done: a chunk is finished when its checks pass, not when its code is written. The design behind each is linked; this page doesn't repeat it.

## At a glance

| chunk | kind | in one line |
|---|---|---|
| [Foundations](#foundations) | set up | repository, contracts, border checks, local setup, CI |
| [Engine package](#engine-package) | build | today's engine moved into a clean package with two calls, without losing accuracy |
| [Jobline](#jobline) | build | our reusable job system: server, libraries, Modal runner |
| [Requests service](#requests-service) | build | the main backend: who is calling, uploads and files, requests, translations, results |
| [CPU agent](#cpu-agent) | build | the worker on our CPU servers |
| [GPU side](#gpu-side) | build | our Modal function and the GPU worker that drives it |
| [Command-line tool](#command-line-tool) | build | the whole path from a terminal, for testing and operators |
| [Queue rules](#queue-rules) | build and configure | turns, CPU-to-GPU moves, failing clearly, the daily GPU limit, reruns |
| [Monitoring and alerts](#monitoring-and-alerts) | build and set up | seeing the system, and being told when it needs a person |
| [Releases](#releases) | build | putting a new engine build everywhere, switching, switching back |
| [Testing and checks](#testing-and-checks) | build | the pretend worker, kill tests, simulated clock, caption replay, real runs |
| [Hosting and infrastructure](#hosting-and-infrastructure) | set up | servers, databases, storage, proxy, CPU nodes, Modal accounts, backups |
| [Measurements](#measurements) | measure | the open numbers (M1–M7) and the facts to verify |
| [Known, not now](#known-not-now) | later | what must come before launch or charging, but isn't designed yet |

## Foundations

| piece | what it is |
|---|---|
| repository | the layout, tools and conventions in [repository](repository.md) |
| contracts | OpenAPI 3.1 for the [API](contracts/api.md), the [job system API](contracts/job-system-api.md) and the [worker protocol](contracts/worker-protocol.md); JSON schemas for the [result](contracts/result.md) and [events](contracts/events.md); example messages for each |
| border checks | `jobline/` imports nothing from quranp; the three systems share only contracts and libraries; *files* and *translations* never touch each other's tables |
| local setup | one command: Postgres, a local S3 stand-in, Jobline, *requests*, the pretend worker |
| CI | runs the border checks, the contract tests and the tests of every chunk on each change |
| secrets | given to programs at start, never in the repository or an image ([operations](operations.md#access-and-secrets)) |

**Checks:** a fresh clone starts with one command; breaking a border or a contract fails CI.

## Engine package

Design: [engine](engine.md), and the careful part, [how it moves](engine.md#how-the-engine-moves).

| piece | what it is |
|---|---|
| move | the 55 modules that really run go into a proper package, logic unchanged |
| new shell | `process` and `translate`; state belongs to the call; a scratch folder per job; returned values and clear error kinds |
| settings | the 133 environment variables sorted into a handful of load settings and call options ([list](engine.md#the-complete-list)); tuned numbers fixed in code; dead switches and their code removed after reading their history |
| progress marks | a mark at least every ~15 s, and a stop check at each |
| the "ears" | one small interface in front of every model |
| three sizes | `engine.audio` (ffmpeg only), `engine.translate` (no speech models), the full engine |
| model bundle and build | models and data in one bundle with a checksum; build ID = code + bundle |
| checking tools | replay, scoring and blind reading move to `checks/` |

**Checks**

* **Captions identical** after the move and again after the new shell: the 101 real videos, the census and the truth sets, old and new code on the **same machine**, every difference read, by the method in the engine's `docs/VERIFY.md`. Not negotiable.
* No environment variable is read anywhere in the package (a scan in CI).
* On the slowest recording, no gap between marks over 15 s on CPU; a stop takes effect within one mark.
* `engine.translate` and `engine.audio` install and run without torch or the models.
* Two jobs in a row in one process give the same captions as each alone: no state leaks between jobs.

## Jobline

Design: [job-system](job-system.md); quranp's configuration: [queues](queues.md).

| piece | what it is |
|---|---|
| storage | the Postgres layout: small `job_active`, history and events partitioned by time, attempts, workers, outbox, overflow budget, pool spending ([data](contracts/data.md#the-job-system-database)); migrations; autovacuum and statement time limits |
| server core | one active copy holding an advisory lock, a spare waiting; configuration checked against its schema |
| client API | enqueue with keys and holders, joining in another pool, get, release, wait estimate, failed list, rerun |
| worker API | hello, ask (long polling, woken in memory), started, report, finish, bye; batched writes |
| placer | mode, fit, turns, oldest; warm hint; overflow rule; pool budget |
| direct claim | for background kinds: `FOR UPDATE SKIP LOCKED`, next-try times, growing waits, expiry |
| timers | lost workers, stuck jobs, pool unavailable, expiry, partition rotation |
| events out | CloudEvents webhooks from the built-in outbox, signed, repeated until received |
| observability | Prometheus metrics, OpenTelemetry traces, health endpoints, queue health |
| Python worker library | `handle(job, progress) -> result`; speaks the protocol; hides the transport |
| Python client library | transactional enqueue into the library's outbox table, and its relay |
| Modal runner | one call per job; call ID saved; marks from Modal's queue; cancel; time limits; credit; cost reported |
| NATS transport | designed, **not built** until a kind needs it |

**Checks:** kill tests (every job finishes exactly once); the rules on a simulated clock; the same key at the same instant gives one job; contract tests from Go and Python; the spare takes over within seconds; load test M7.

## Requests service

Design: [requests](requests.md), [API](contracts/api.md).

| piece | what it is |
|---|---|
| who is calling | guest identities and tokens, operator keys, limits per guest and per address |
| files module | register; signed upload links (one, or multipart above 100 MB); upload streamed through the API; confirm and check; file hash |
| extract worker | `extract` jobs: read, check length, 16 kHz mono with `engine.audio`, store, audio hash |
| requests core | states; enqueue through the client library; job events received idempotently; translate; done; `poll_after`; cancel; capacity, including "GPU closed for the day" |
| failed requests | a user's own list and rerun; the operator calls under `/v1/ops/` |
| translations module | the list of sources; `engine.translate`; stored translations; adding a source later |
| result format 1 | built from the engine's result, with version and build |
| time record | one per finished request |

**Checks**

* The whole path for a raw video and for a separate audio file, through both upload paths.
* A multipart upload resumes after a failed part; a link writes only its own place and size; a file never confirmed can't be processed.
* A guest asking for another's file or request gets "not found"; operator calls refuse a guest token.
* A turn key sent by a client is ignored.
* The same audio from two guests is processed once; a GPU request joining a waiting CPU job moves it to the GPU queue; `force` works for operators only.
* A request repeated with its `Idempotency-Key` makes no second request.

## CPU agent

Design: [processor](processor.md#cpu-nodes).

| piece | what it is |
|---|---|
| agent | on the worker library; two engine processes, each a place; restarts a process that won't stop |
| reports | build, CPU type, free places, free memory, CPU time taken by the host |
| storage | reads working audio; writes the result first, reports it after; its own limited storage key |
| install | engine package, model bundle, key, start: it registers itself |

**Checks:** real recordings through the queue give the same captions as the engine alone; a node killed mid-job loses only that attempt; a hanging job is stopped and retried; a new CPU type reproduces known results before it takes real jobs.

## GPU side

Design: [processor](processor.md#gpu-workers-and-modal).

| piece | what it is |
|---|---|
| Modal function | the engine on an A10G; memory snapshot; one job per container; idle wait 5 s; marks into Modal's queue; never calls us |
| GPU worker | the Modal runner pointed at our function; warm hint; credit counted and corrected daily, stopping at 95 %; pausing after repeated failures; a 1-hour audio link made when the call starts; cost of each call reported |
| deploy | to every account, ending with test requests so slow first starts never reach users |

**Checks** (these spend Modal credit: each run is announced with its cost and needs the owner's OK): the same captions as CPU within the known differences (F13); a GPU worker killed mid-call finds its call again; a cancelled call leaves no container running; two accounts share the work and one paused account doesn't stop the other; cold start, cost per job and the credit count measured against Modal's figures.

## Command-line tool

`quranp process recitation.mp4 --mode gpu --source yusuf_ali`, with a guest token or an operator key; plus operator commands (failed list, rerun many, register files already in storage).

**Checks:** the whole path works from it alone; it is what the real-run checks use.

## Queue rules

Design: [queues](queues.md). Built in Jobline as general rules, configured for quranp in `config/jobline.yaml`.

| piece | what it is |
|---|---|
| fair turns | turn key = guest identity; no lanes |
| CPU-to-GPU moves | the overflow rule: CPU wait over 5 min, GPU completely idle, 20 min of audio an hour, GPUs left free |
| a mode that can't work | `gpu_unavailable`, `cpu_unavailable` after the 2-minute grace period |
| daily GPU limit | the `gpu` pool's budget; `gpu_daily_limit`; reset at midnight UTC; moves stop |
| tries and time limits | per kind ([queues](queues.md#time-limits)) |

**Checks:** all of them on a simulated clock against the real configuration; then once for real with the pretend worker: overload the CPU queue, stop every GPU worker, set the GPU limit to a few cents and use it up.

## Monitoring and alerts

Design: [operations](operations.md#monitoring).

| piece | what it is |
|---|---|
| views | right now; one request from start to finish; over time; quality per engine build |
| alerts | the list in operations, one small sender per channel |
| outside health check | a service outside ours calling `/healthz` every minute |
| logs and traces | every line with the request's trace ID |

**Checks:** every alert is made to fire once on purpose and reaches a person; "what happened to my video?" is answered from one view.

## Releases

Design: [processor](processor.md#releasing-a-new-engine-build).

| piece | what it is |
|---|---|
| current build | one setting in Jobline; places on another build get no work |
| prepare everywhere | one command: upload the bundle, deploy to every Modal account, install on every node |
| real test | one short recording on a node and on every account, compared with the known result |
| shadow run | optional, a small share of real jobs on the new build |
| switch and back | the setting; the previous build stays installed |

**Checks:** switching and switching back under load loses nothing; an account whose deploy failed is reported and gets no work.

## Testing and checks

The tools the other chunks' checks rely on ([operations](operations.md#testing)).

| piece | what it is |
|---|---|
| pretend worker | speaks the real protocol; can be slow, silent, crash, report twice, send nonsense |
| kill tests | stop each program at every point of a request; it must finish exactly once |
| simulated clock | runs an hour of queue rules in a moment |
| contract tests | both sides of every call against the same example messages |
| caption replay | old and new engine over the same recordings on the same machine, every difference read (from the engine's existing tools) |
| real runs | after every deployment, one short recording on a node and on every Modal account |
| load test | thousands of waiting jobs; M7 |

**Checks:** each tool is itself shown to catch a planted fault: a lost job, a broken contract, a changed caption.

## Hosting and infrastructure

Design: [operations](operations.md).

| piece | what it is |
|---|---|
| always-on server | *requests*, the extract worker, Jobline and its spare, the GPU workers |
| managed Postgres | two databases, daily backups, point-in-time recovery |
| Cloudflare | R2 buckets; the proxy in front of the API |
| CPU nodes | real candidates priced and timed (M4); not the current burstable AWS server |
| Modal accounts | set up, with credit and limits recorded |
| secrets and keys | per program, withdrawable alone |

**Checks before real users:** a database restore has been tried; the kill tests and the caption check pass on the deployed system, not only in CI; the daily GPU limit and the guest limits are set.

## Measurements

| # | what | decides |
|---|---|---|
| M1 | how often a quick "any recitation?" check would miss a real one | the early exit |
| M2, M6 | two jobs in one GPU process or container: do they slow each other down? | sharing models; back to two jobs per container |
| M3 | memory and time with all translation sources loaded | how *translations* loads them |
| M4 | real CPU server candidates: price, speed, identical captions | which CPU servers |
| M5 | how well audio length predicts a job's time | waiting times shown; the "overwhelmed" check |
| M7 | jobs a second our Postgres layout takes before claims slow down | when a kind moves to the broker |
| done | Cloudflare R2: a signed upload link pins the size and type; multipart with one signed link per part works; SeaweedFS matches with authentication on ([check](notes/2026-12-24-storage-compatibility.md)) | the upload design's details |
| verify | memory sharing with the precompiled model the worker uses (F34) | memory per CPU node |

Details and costs: [not-now](not-now.md#to-measure).

## Known, not now

Not designed yet, but on the list so they aren't forgotten ([not-now](not-now.md)):

* **Before the apps launch:** deleting a user's data, as the app stores require.
* **Before charging money:** the translation licences checked again (F28); accounts, plans and payments as a module of the backend.
* **When the app needs them:** push notifications, a live progress stream, webhooks and keys for outside clients, app attestation.
* **Engine improvements**, each after its measurement: early exit, shared GPU models, fewer Whisper calls, faster process start ([engine](engine.md#speed-ideas)).
