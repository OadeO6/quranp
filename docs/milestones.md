# Milestones

A milestone is a goal that can be seen working, with the slices of [work-plan](work-plan.md) chunks that reach it. Like the rest of the design, a milestone's scope is a baseline ([0074](decisions.md#scope-and-way-of-working)): it changes when building shows a better cut, with the reason written down.

## Milestone 1: the foundation, connected, and Jobline's solid core

Agreed with the owner on 2026-12-24. It replaces two larger drafts ([where to start](notes/2026-12-23-where-to-start.md)). Handed to the building session with [this brief](notes/2026-12-24-milestone-1-handover.md). Progress: [the log](notes/2026-12-24-milestone-1-log.md). Built and waiting for review: [the report](notes/2026-12-24-milestone-1-report.md).

**The goal:** the whole foundation in place: every technology we rely on set up, the backend's abstraction layers built and connected, the groundwork for logs, metrics and traces, two health endpoints, and Jobline's core built as the base for everything after it. At the end we have a **fully working backend skeleton** and a **working job system**, proven by tests, with no product features beyond the two small modules that prove the layers. No engine, no GPU, nothing facing the internet.

### What it contains

**1. Repository and tooling** ([repository](repository.md))

* `~/quranp` becomes a local git repository (the owner made the private GitHub repository `OadeO6/quranp` and pushes to it; the building session doesn't). Only the folders that get code now: `backend/`, `jobline/`, `contracts/`, `config/`, `dev/`, `tests/`, `tools/`, with `docs/`, `origin-docs/`, `AGENTS.md`, the `justfile`, the uv workspace and `.gitignore`.
* Python 3.12 in a uv workspace; ruff, mypy, pytest, import-linter, pre-commit. Go: pgx, sqlc, goose, oapi-codegen, slog, golangci-lint, testcontainers-go.
* Code generation: Jobline's OpenAPI → Go server code and Python models; the backend's OpenAPI exported and committed; checks that fail when generated code or the committed API drift.
* `dev/`: one command starts Postgres (databases `quranp` and `jobline`), SeaweedFS with authentication, Jobline, the backend and pretend workers; `just dev-observed` adds Grafana's all-in-one OpenTelemetry container for logs, metrics and traces ([0087](decisions.md#scope-and-way-of-working)).
* CI workflow files (GitHub Actions), and `just check` running the same locally: lint, types, tests against real Postgres, border checks, contract drift, the docs check.

**2. The backend skeleton, fully working** ([repository](repository.md#backend-the-main-backend))

* Every abstraction in [where we abstract](repository.md#where-we-abstract-and-where-we-dont), in place and used: each module's `service.py`, `rules.py`, `store.py`, `tables.py`; the unit of work with `tx.enqueue`; the caller (guest or operator) passed into every service; the storage adapter; the Jobline client; the clock; ID making; typed errors returned as RFC 9457 problem responses; typed settings; one wiring file.
* **Safe repeats:** `Idempotency-Key` as one piece of the platform, used by every `POST` of this milestone ([0075](decisions.md#the-three-systems), [how](contracts/api.md#asking-twice)).
* The [database-access rules](repository.md#database-access-stores-and-a-light-unit-of-work), all of them.
* Two real modules, to prove the layers end to end:
  * **guests**: create a guest identity and token; the operator key; authentication;
  * **files**: register a file, one signed upload link (up to 100 MB), confirm with a check of size and type ([uploads](requests.md#uploads)).
* A diagnostic job kind, **`echo`**: an operator call creates one through the unit of work; a pretend worker runs it; its event comes back and is stored once. It proves the whole job path without product features, and stays as the smoke test after each deployment.
* *Requests* and *translations* are not built yet: their folders appear with their first code.

**3. Health endpoints**, on the backend and on Jobline

* **`/healthz`**: alive and reachable. No dependency calls, answers in milliseconds, with the version and build.
* **`/readyz`**: every dependency checked in parallel with short timeouts. Backend: Postgres, object storage, Jobline, and the age of the oldest undelivered outbox message. Jobline: its database, and whether it holds the active lock. 200 when all are fine; 503 naming what failed. The per-dependency detail is shown only to the operator key; others see only the status.

**4. Logs, metrics and traces: the groundwork** ([monitoring](operations.md#monitoring))

* Logs: JSON lines on stdout with the trace ID (structlog in Python, slog in Go).
* Traces: OpenTelemetry everywhere; the trace context travels from the backend to Jobline, into the job, to the worker, and back with the event, so one request is one trace.
* Metrics: HTTP rate, errors and latency; database pool; outbox lag; jobs waiting per kind; claim time; live workers.
* No alerts and no production monitoring choice yet.

**5. Jobline's core, as the base for the rest** ([job-system](job-system.md))

* The full Postgres layout now: small active-jobs table, history and events partitioned by time, attempts, workers, outbox, holders. Budget and overflow tables come by migration when used.
* One active server under an advisory lock; another copy waits.
* Client API: enqueue by key (holders, joining), get, release, failed list, rerun. Worker API: hello, ask (long polling, woken in memory), started, report, finish, bye.
* Direct claim for background kinds; the placer for placed kinds (mode, fit, turns) as a pure function, so budgets and overflow plug in later.
* Timers: lost workers, stuck jobs, retries with growing waits, expiry.
* Events out: signed CloudEvents webhooks from the built-in outbox, repeated until received.
* The Python client library (transactional enqueue: outbox table and relay) and worker library (`handle(job, progress)`); the pretend worker.
* Not yet: the Modal runner, budgets, overflow, "pool unavailable", NATS, partition archiving.

### Done when

1. From a fresh clone, `just setup` and `just dev` bring everything up; `just check` passes.
2. `/healthz` answers at once on both programs; `/readyz` turns 503 within about 2 s when Postgres, storage or Jobline is stopped, names which, and returns to 200 when it is back.
3. The backend works: a guest gets a token and uses it; the same `POST` sent twice with its `Idempotency-Key` does its work once and answers the same; a file is registered, uploaded through its signed link and confirmed on SeaweedFS, and once on the R2 bucket `quranp-dev` by changing only the five storage settings; a guest asking for another guest's file gets "not found"; errors come back as problem responses.
4. Jobs: an operation that rolls back leaves no job; `echo` jobs flow through pretend workers and their events come back and are stored once; **killing Jobline, the backend, the relay or a worker at any point never loses a job and never runs one twice**, shown by automated kill tests. Exactly: a job starts again only after its worker is declared lost; many workers asking at once never get the same job; an attempt declared lost can no longer report or finish; one result counts and one event is stored.
5. One request appears as a single trace across the backend, the relay, Jobline, the worker and back, the trace context being stored with the job in the outbox; its log lines carry the same trace ID; the metrics appear in local Grafana.
6. Every part was reviewed by an independent reviewer and its findings fixed; the docs and the code agree, with a decision line for every justified change.

## Milestone 2: real captions, end to end, on CPU

Agreed with the owner on 2026-12-28, after milestone 1 was reviewed and found done. Handed to a new building session with [this brief](notes/2026-12-28-milestone-2-handover.md). **Since 2026-12-31 it is built in two tracks, with a lean way of checking it and the engine's correctness on Modal's GPU: [the note](notes/2026-12-31-milestone-2-scope-cut.md). The scope below is unchanged.** Resumed in a fresh session on 2026-12-29 ([resume](notes/2026-12-29-milestone-2-resume.md)). Progress: [the log](notes/2026-12-28-milestone-2-log.md), and [the engine track's](notes/2026-12-31-milestone-2-engine-log.md).

**The goal:** a real recording, uploaded through our API, asked for on CPU, comes back as real captions with a translation, **identical to today's engine**, through the whole system and with every guarantee of milestone 1 still holding. This is the first milestone that does the product's actual work.

### What it contains

**1. The engine package** (`engine/`; design: [engine](engine.md))

* **First, the two light parts**, because the backend needs them: `quran_engine.audio` (read a file, make the working audio, 16 kHz mono FLAC, and its audio hash with the extractor version; ffmpeg pinned) and `quran_engine.translate` (the sources with their status and credit line, the default source, the text of a source for a result).
* **The move:** the modules that really run go into the package, logic unchanged, guarded by **the caption gate** (old and new code on the same recordings, on the same machine, every difference read). The engine's old repository is the source and is never changed.
* **The engine's outside, as the rest of the system will always see it:** `process(audio, options, on_progress, cancel)` with progress marks at least every ~15 s on CPU, a stop at the next mark, clear error kinds, and a result as [contracts/result](contracts/result.md) describes.
* **The model and data bundle:** a manifest with every file's size and checksum, kept on this machine for now; the build ID is the code's commit plus the manifest's checksum.
* Not yet: the 133 settings cut to a handful, state per call, the "ears", speed ideas.

**2. The backend's product path** (design: [requests](requests.md))

* **The extract worker:** `extract` jobs make the working audio from a raw video (the audio is extracted) or from an audio file (brought to the working form), check the length limit, store the working audio, and return its hash, length and place. Before reading, it checks that the file's content is still the one confirmed ([0086](decisions.md#the-three-systems)). The *files* module records the audio identity when the job's event arrives.
* **The requests module:** a request names **one source file**, a mode and sources ([0088](decisions.md#the-three-systems)); the states from `received` to `done`, `failed` or `cancelled`; processing jobs keyed by audio hash, options and minimum version, with the guest as the turn key; reuse of a finished result and joining a running job, a GPU request moving a waiting CPU job; progress with `poll_after`; the result; adding a source without new processing; cancelling; failed requests and reruns for users and operators; the time record; the catching-up loop.
* **The translations module:** the list of sources, translating in process with `quran_engine.translate`, stored translations.
* **Result format 1**, built from the engine's result.
* **Multipart uploads**, because phone videos are larger than the 100 MB one link takes.
* **"A mode that can't work"** in Jobline: with no usable GPU worker for 2 minutes, GPU requests fail with `gpu_unavailable` instead of waiting for ever. There is no GPU side yet, so this is how GPU requests behave in this milestone.

**3. The CPU agent** (`processor/cpu-agent/`; design: [processor](processor.md#cpu-nodes)): on Jobline's worker library; two engine processes, each a place, each loading the engine once; reads the working audio, runs `process`, reports its marks, writes the result before reporting it, stops when asked and ends a process that doesn't stop within 30 s.

**4. The command-line tool** (`cli/`): `quranp process <file> --mode cpu --source yusuf_ali`, with a stored guest token or the operator key: registers and uploads the file (single or multipart), confirms it, asks for processing, shows the progress and saves the result; and the operator's failed list and reruns.

**5. CI that doesn't fail on a network hiccup:** Go tools and modules cached, downloads retried. The first run on GitHub failed only because a download timed out.

**Not in milestone 2:** the GPU side and Modal; the daily GPU limit; CPU-to-GPU moves; releases and switching builds; hosting, Cloudflare and limits per guest; alerts; the engine's inner cleanup.

### Done when

1. A real recording gives captions **identical** to today's engine. Two things show it together ([0101](decisions.md#the-engine), [0108](decisions.md#scope-and-way-of-working)):
   * the pilot set of 35 real videos through the engine's `process` on Modal, old and new in the same container;
   * three recordings through `quranp process` on CPU on our server, the whole system, each compared with today's engine run on CPU on the same machine: a raw video, a separate audio file and one more, each with a translation, and every result validates against format 1.
2. The engine passes the caption gate ([0101](decisions.md#the-engine)): the pilot set through the moved core alone, then through `process`; and once, through the moved core, the full replay sets (the 101 videos, the census and the truth sets). `process` wraps the core and changes nothing it computes.
3. The same audio from two guests is processed once; a second request joins the running job; a GPU request joining a waiting CPU job moves it; adding a source after the result needs no new processing.
4. A file that isn't audio fails with `not_audio`, one over 60 minutes with `too_long`, a GPU request with no GPU worker with `gpu_unavailable` after the grace period; each can be rerun; content swapped after its confirmation is refused.
5. Progress moves at least every ~15 s on CPU, and a cancel stops the work within one mark.
6. The kill tests now also kill the CPU agent and its engine processes in the middle of a job, and the extract worker: nothing accepted is lost, nothing is done twice, one result counts.
7. A multipart upload resumes after a failed part.
8. One request is one trace across the backend, the extract job, the processing job and the translation.
9. Every part passed its whole suites on GitHub's CI and was reviewed once by a fresh, isolated reviewer, and its findings are fixed, each with a test of its own ("Finishing a part" in `AGENTS.md`); the docs and the code agree, with a decision line for every justified change.
