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
