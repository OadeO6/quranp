# The repository: layout, tools and conventions

One repository for everything ([0053](decisions.md#scope-and-way-of-working)), laid out so that the borders between the systems are folders, the borders are checked by machines, and Jobline can leave for a repository of its own without changes ([0071](decisions.md#the-three-systems)).

## The top level

```
quranp/
├─ AGENTS.md            rules and commands for people and coding agents: borders, checks, what never to do
├─ README.md            how to start: one command, then where to read
├─ justfile             every common command: setup, dev, test, check, codegen, models
├─ pyproject.toml       the Python workspace (uv): lists the Python packages below; uv.lock beside it
├─ .github/workflows/   CI, one workflow per area, run only when its folders change
├─ docs/                the main source of truth
├─ origin-docs/         the full record behind it, not edited any more
├─ config/              settings, per environment, checked against schemas
├─ contracts/           what quranp's systems exchange, written once, language-neutral
├─ engine/              the engine package (Python), used by the processor and, in its light sizes, by the backend
├─ jobline/             the job system (Go server, Python libraries); its own versions; leaves for its own repository later
├─ libraries/           what several of our programs share and that isn't Jobline's: worker-kit
├─ backend/             the main backend: the requests service and the extract worker
├─ processor/           runs the engine: the CPU agent, the GPU worker, our Modal function
├─ cli/                 the `quranp` command
├─ checks/              the engine's quality tools: the caption gate; later scoring and blind reading
├─ tests/               tests across systems: the whole path, kill tests across programs, real-storage and real-run checks
├─ dev/                 local development only: the compose file, SeaweedFS development keys, sample data
├─ deploy/              what runs on servers: Docker images, the server's compose file, CPU node setup, observability config
└─ tools/               repository scripts: setup, border checks, code generation; the docs check is `docs/check.py`
```

**The tree is where we are heading, not a scaffold to create on day one.** A folder or module is made when its first real code lands, and not before ([0073](decisions.md#the-three-systems)).

**Why these folders.** Each of the three systems is one folder (`backend/`, `jobline/`, `processor/`). The engine sits at the top level because two systems use it: the processor runs it whole, and the backend uses its light `audio` and `translate` parts. `contracts/` is the only thing the systems share besides libraries: Jobline's own, and `libraries/worker-kit` for whatever runs jobs ([0093](decisions.md#the-three-systems)). `config/` is the code-side home of [contracts/settings](contracts/settings.md).

## Inside each folder

### `contracts/`: what quranp's systems exchange

```
contracts/
├─ codegen.sh  check.sh          generates the models below from the schemas; fails if they aren't those
├─ api/openapi.json              the public API, exported from the backend and committed
├─ jobs/                         what quranp puts through Jobline
│   ├─ extract.input / extract.result.schema.json
│   ├─ process.input / process.result.schema.json   places in storage, options, build
│   └─ processed.schema.json     what the engine found, as it lies in storage (contracts/result)
├─ result/result.v1.schema.json  result format 1, as callers see it
├─ examples/                     example messages; both sides' tests use the same ones
└─ python/quranp-contracts/      Pydantic models generated from the schemas, committed
```

Jobline's own API and worker protocol are **not** here: they belong to Jobline (`jobline/api/`), because Jobline must not know quranp exists.

### `engine/`: the engine package

```
engine/
├─ pyproject.toml            package quran-engine; extras: process-cpu, later process-gpu
├─ src/quran_engine/
│   ├─ audio.py              read a file, make the working audio and its audio hash (ffmpeg only)
│   ├─ translate.py          the sources, and the text of one for a result (no speech models)
│   ├─ process.py            the run as the rest of the system sees it: marks, stop, error kinds
│   ├─ marks.py              where the core says how far it is (0120)
│   ├─ result.py             what was found in a recording, in the words of contracts/
│   ├─ bundle/               the model and data bundle: manifest.json names every file with its size and checksum (the files live outside git)
│   ├─ places.py             where the bundle and the work folder are
│   └─ core/                 the decoding and repair passes, carried over with their history (0092)
└─ tests/                    core/: the tests that came with the core; they need the bundle
```

* **Three sizes from one package:** installing `quran-engine` alone gives `audio` and `translate` without torch; `quran-engine[process-cpu]` or `[process-gpu]` adds the speech models' libraries, each from its own PyTorch index. The workspace's usual environment has the light size; the whole engine has one of its own, `.venv-engine` (`just setup-engine`), so nobody needs 1.6 GB of libraries to work on anything else.
* **The core is one folder with rules of its own** ([0092](decisions.md#the-engine)): it keeps its formatting, and nobody outside the package imports it.
* **The build ID** is the code's commit plus the bundle manifest's checksum.
* **History comes along.** The modules that move keep their git history, imported from the old repository with `git filter-repo` on a copy (never on the original), so `blame` still explains why a threshold is what it is. It begins on 2026-11-23, when the old repository's folder did. The old repository stays as it is, with its `docs/ISSUES.md`.

### `jobline/`: the job system

```
jobline/
├─ README.md  CHANGELOG.md   its own versions
├─ codegen.sh                generates the Go and Python code from api/
├─ api/                      OpenAPI 3.1: client.yaml (enqueue, get, release, failed, rerun), worker.yaml (the worker protocol)
│                            config.schema.json: what a project's configuration may say
│                            examples/: messages both sides must accept, and messages both must refuse
├─ server/                   Go module
│   ├─ Dockerfile            its image, which leaves with it
│   ├─ cmd/jobline/          the program: serve, migrate, keys
│   ├─ internal/
│   │   ├─ jobs/             the life of a job: its rules as plain functions (life.go), and the transactions that save them, timers included
│   │   ├─ placer/           who gets which slot in a placed pool: a pure function
│   │   ├─ dispatch/         the workers' open asks, woken in memory
│   │   ├─ events/           delivers the outbox as signed webhooks
│   │   ├─ leader/           the lock that keeps one copy active
│   │   ├─ httpapi/          the front door: keys, checks against the contract, no rules
│   │   ├─ api/              generated from api/, and the check of messages against it
│   │   ├─ store/            SQL queries (sqlc) and numbered migrations
│   │   ├─ access/  config/  health/  telemetry/  version/
│   │   └─ clock/            real and simulated time, for the rule tests
│   ├─ test/                 the real program as a process: kill tests, takeover, a database that goes away
│   └─ tools/                the Go tools' versions
└─ python/                   members of the uv workspace
    ├─ jobline-client/       transactional enqueue: outbox table and relay; adapters for psycopg and SQLAlchemy
    ├─ jobline-worker/       handle(job, progress) -> result; speaks the worker protocol
    ├─ jobline-modal/        the Modal runner
    └─ jobline-testing/      the pretend worker and test helpers
```

**Nothing in `jobline/` imports anything outside it.** When a second project uses it, the folder moves to its own repository as it is.

### `backend/`: the main backend

```
backend/
├─ requests/                     the requests service (FastAPI)
│   ├─ pyproject.toml            its packages, its borders (import-linter) and its test settings
│   ├─ src/quranp_backend/
│   │   ├─ main.py               the program: serve, migrate, operator-key, openapi
│   │   ├─ app.py                the two faces: the public API, and what is only for our own programs
│   │   ├─ api/                  HTTP only: routes, authentication, request and response models, errors, safe repeats
│   │   ├─ wiring.py             builds the adapters and the services from the settings; knows every module
│   │   ├─ guests/               module: guest identities, tokens, operator keys; later limits
│   │   ├─ requests/             module: request states, following their jobs, failed list, reruns, time records, catching up
│   │   ├─ files/                module: registration, upload links, confirmation, audio identities
│   │   │   ├─ service.py        its operations, one function each; the only file other code imports
│   │   │   ├─ rules.py          its rules as plain functions: states, what may change; no database, no I/O
│   │   │   ├─ store.py          reading and writing its tables inside the transaction it is given; never commits
│   │   │   └─ tables.py         its tables (SQLAlchemy), in its own Postgres schema
│   │   ├─ diagnostics/          module: the echo, which goes the whole way of a job; the smoke test after a deployment
│   │   ├─ translations/         module: sources, translating, stored translations
│   │   └─ platform/             plumbing shared by the modules, knowing none: the unit of work, the storage adapter, the clock, IDs, errors, the caller, kept answers, settings, health, telemetry
│   ├─ migrations/               Alembic, one history; each module's tables in its own Postgres schema
│   └─ tests/
└─ extract-worker/               runs `extract` jobs (owned by the files module); on jobline-worker, worker-kit and quran_engine.audio
```

* **Every module has the same four parts** (shown for *files*). Others import only its `service.py`, never its tables or internals; import-linter enforces it.
* **A service owns the transaction.** Each operation is one unit of work: the service opens the transaction, the stores read and write inside it and never commit, and `jobs.enqueue(tx, …)` joins the same unit of work. That is what makes transactional enqueue work ([consistency](consistency.md)).
* **Every way in uses the services:** the HTTP routes, the endpoint that receives Jobline's events, and the catching-up loop. No rule lives in a route.
* **Rules are plain functions**, tested without a database. The outside world (storage, Jobline, the clock) is reached through small adapters in `platform/`, replaced by fakes in tests.
* **Abstractions are placed on purpose**, at the borders, not everywhere ([below](#where-we-abstract-and-where-we-dont)).
* **Workers never touch the backend's database.** The extract worker writes the working audio to storage and returns the audio hash, length and place as its job result; the *files* module records them when the job event arrives.
* **The business logic**, when designed, becomes another module here ([0067](decisions.md#the-three-systems)).

#### Where we abstract, and where we don't

The rule: **put an abstraction where something will change, must be swapped, or must be replaced in tests, and keep the inside of a module concrete.** A good abstraction here is a small surface hiding a lot (a module's `service.py`, the storage adapter), not a layer that passes calls along.

**Abstractions we build from the start**

| abstraction | what it hides | why it earns its place |
|---|---|---|
| **a module's `service.py`** | the module's tables, queries and rules | the border between modules; what lets a module become a service later |
| **the unit of work** (`uow()`, with `tx.enqueue`) | transactions and the Jobline outbox | one owner of each transaction ([rules](#database-access-stores-and-a-light-unit-of-work)) |
| **the store** per module | SQL | queries in one place, tested on real Postgres |
| **the caller** passed into every service call (a guest or an operator) | who is asking | privacy and the operator-only rules are checked in one place, the services, never in routes |
| **storage**: sign an upload, sign the parts, finish a multipart upload, check an object, sign a read, stream an upload | the S3 API | R2 or SeaweedFS by settings; a fake in tests; one place to change if we ever leave S3 |
| **the Jobline client** | enqueue, get, release, rerun | owned by Jobline's library; the backend never speaks HTTP to Jobline itself |
| **the clock** | the time now | the daily GPU limit, expiries and poll hints are tested by moving time |
| **ID making** | our prefixed IDs (`f_…`, `r_…`) | one format, everywhere |
| **errors** | a small set of typed errors (not found, conflict, not uploaded, limit reached) | mapped to HTTP answers in one place, in `api/` |
| **settings** | the configuration files and the environment | one typed object, read once |
| **wiring** | which adapter goes where | one place (`wiring.py`, above the modules, [0085](decisions.md#the-three-systems)) builds the real adapters from settings; tests build the same with fakes; FastAPI's `Depends` hands them to routes. No dependency-injection framework |

The same thinking outside the backend: **the engine's "ears"** hide where the models live; **the worker library's `handle(job, progress)`** hides the protocol from every worker; **Jobline's placer is a pure function** (waiting jobs, free places, budgets, the time) → choices, so its rules are tested without a database.

**Abstractions we leave out, and why**

| left out | why |
|---|---|
| a generic repository base class with create, read, update, delete | our important queries are specific (conditional state changes, claims, filtered lists); generic CRUD hides them and invites chatty access |
| an interface for a thing with one implementation and no need for a fake (such as each store) | it would be a second place to change for nothing; one is added when a second implementation or a test seam appears |
| an event bus between modules inside the backend | modules call each other's services in one transaction; events and outboxes are for crossing systems |
| CQRS, aggregates and factories, plugin systems | they answer problems this backend doesn't have |

Like everything here this is a baseline ([0074](decisions.md#scope-and-way-of-working)): when a real need for another abstraction appears, it is added, with its reason.

#### Database access: stores and a light unit of work

The backend uses the **repository pattern** (each module's `store.py`) with a **light unit of work** (owned by its `service.py`). "Light" means SQLAlchemy's session is the unit of work, which it already is; we add only a small wrapper and the rules below, and no generic repository classes.

| rule | why |
|---|---|
| **One operation, one transaction.** A service function opens the unit of work (`async with uow() as tx:`), does everything, and commits once; any error rolls it all back | the request's change, its stored event and its job are all or nothing |
| **The unit of work carries the Jobline enqueue:** `tx.enqueue(kind, key, holder, input)` writes the job into the outbox in that same transaction | transactional enqueue ([consistency](consistency.md)) needs exactly one owner of the transaction |
| **Stores never commit or open transactions.** They take the transaction they are given and run the queries their module needs; no shared base class with generic create/read/update/delete | SQL stays in one place per module, testable against a real database, and nothing commits halfway |
| **Across modules, a service joins the caller's unit of work.** When *requests* asks *files* whether a file is uploaded while creating a request, it passes its `tx`, so both happen in one transaction | the modules share one database precisely so that this is one transaction ([0063](decisions.md#the-three-systems)) |
| **ORM objects never leave their module.** Services return plain dataclasses | another module can't lazily load our tables through an object, which would break the border unseen |
| **No lazy loading** (relationships set to raise); stores load what they need explicitly | async SQLAlchemy can't lazy-load anyway, and explicit queries show their cost |
| **State changes are conditional updates:** `UPDATE … SET state = 'translating' WHERE id = … AND state = 'processing'`; no row changed means someone else moved it first, so read again | no locks held, and two deliveries of the same event can't both act |
| **An incoming event is stored once, in the same transaction as what it causes** (a unique event ID) | a repeated event changes nothing |
| **No network call while a transaction is open.** Storage checks, Jobline calls and translations that load data happen before the unit of work opens or after it commits; creating a signed link is local computation and may happen inside | transactions stay a few milliseconds long, which also keeps Postgres healthy |

**Tests:** rules without a database; stores and services against a real Postgres (testcontainers), never mocked SQL; storage and the clock replaced by fakes.

### `processor/`

```
processor/
├─ cpu-agent/        on jobline-worker and worker-kit: the agent, and the engine's process with what the two say to each other. Its tests have an engine that only pretends
├─ gpu-worker/       the Modal runner, configured for our function and accounts
└─ modal-app/        our Modal function: image, GPU, snapshot, one job per container; calls quran_engine
```

### `config/`, `checks/`, `tests/`, `dev/`, `deploy/`, `tools/`

```
config/
├─ jobline.yaml          quranp's kinds, pools and rules (turns, overflow, budget, tries, time limits)
├─ backend.yaml          limits, upload sizes, link lifetimes, poll hints
├─ processor.yaml        places per node, Modal accounts' limits, idle wait
└─ local/  server/       what differs per environment (never secrets)

checks/                  the caption gate, on Modal (0101), and the engine's tests with the models there; later scoring and blind reading, moved from the engine. Recording sets stay outside git

tests/                   across systems: the whole path through the real programs with the pretend worker; outages and kill tests across programs; later the real-run checks after a deployment. The upload checks stand beside the storage adapter and also run against the R2 bucket `quranp-dev`, by hand and rarely (`just check-real-storage`). Unit tests stay beside each package, and Jobline keeps its own tests inside jobline/

dev/
├─ compose.yml           Postgres, SeaweedFS (authentication on), Jobline, backend, extract worker, pretend worker
├─ observability.yml     laid over it by `just dev-observed`: Grafana's all-in-one container, and our programs sending it their logs, metrics and traces
├─ observability/        what the collector does with them, and the dashboard
├─ seaweedfs/            the S3 identities file with development keys
└─ samples/              a few short recordings and expected results for local runs

deploy/
├─ compose.server.yml    the always-on server
├─ images/               one Dockerfile for our Python programs, with a target for each: backend, extract-worker, cpu-agent, later gpu-worker (Jobline's is in its own folder, because it leaves with it)
├─ cpu-node/             setting up a CPU node: the agent as a service, the model bundle
└─ observability/        dashboards, alert rules, collector config

tools/                   setup, border checks, code generation (the docs check is `docs/check.py`)
```

## Contracts: how a change stays in step

| contract | written as | the code on each side |
|---|---|---|
| Jobline's client API and worker protocol | **OpenAPI 3.1, written by hand first** (`jobline/api/`) | Go server code generated with oapi-codegen; Python models generated with datamodel-code-generator |
| job inputs and results (`process`, `extract`) | **JSON Schema 2020-12, by hand first** (`contracts/jobs/`) | Pydantic models generated into `quranp-contracts`, used by the backend and the processor |
| the public API | **the FastAPI code first**; the OpenAPI it produces is committed to `contracts/api/` | the front end generates its client from the committed file |

* **Why two ways.** Jobline is written in Go and used from Python, so its contract must be the source both sides are generated from. The public API is served only by FastAPI, which produces an exact OpenAPI by itself; writing it twice would only add a chance to disagree.
* **The contract is also the check at the door.** An OpenAPI 3.1 schema is plain JSON Schema, so Jobline's server checks every message body against the contract itself; a limit is written once.
* **CI fails** when generated code is out of date with its source (checked on a copy of `jobline/` alone in an empty folder, which also shows that it can leave), when the backend's API differs from the committed file, or, on a pull request, when a change to the public API would break existing clients (oasdiff).
* **Generated code is committed**, so reading and reviewing it needs no tools.

## The tools that matter for the foundations

| area | choice | why |
|---|---|---|
| repository and CI | Git, a private GitHub repository, GitHub Actions | where the engine's repository already is; free enough; per-folder workflows |
| command runner | `just` | one file of named commands for both languages, readable by people and agents. CI calls the same recipes, so the two can't differ |
| the tools' own versions | pinned in the repository: Python tools (and `just`, shellcheck) in a uv dependency group, Go tools as `tool` lines in `go.mod` files of their own (`jobline/server/tools/` for Jobline, `tools/` for actionlint, `tools/oasdiff/`), images in the compose file, CI actions by commit | a fresh clone gets the same versions everywhere; the Go tools' many dependencies never mix with the server's; `just setup` refuses another `just`. Only uv itself may differ, within one minor version: it installs what `uv.lock` says, whichever patch version it is |
| Python | **3.12** for everything | the engine's tested version; torch builds exist for it |
| Python packages | **uv** workspace, one `uv.lock` | one consistent set of versions; each image installs only its own member (`uv sync --package …`) |
| Python quality | ruff (lint and format), mypy, pytest, import-linter, pre-commit | standard, fast; import-linter is what enforces the module borders |
| Go | current stable Go; pgx (Postgres), sqlc (typed SQL), goose (migrations), net/http with oapi-codegen, slog, golangci-lint, testcontainers-go | plain standard library where it suffices; hand-written SQL kept checkable, which the queue's `SKIP LOCKED` claims need |
| contracts | OpenAPI 3.1, JSON Schema 2020-12, oapi-codegen, datamodel-code-generator, a breaking-change checker in CI | above |
| backend | FastAPI, Pydantic 2, SQLAlchemy 2 with psycopg 3, Alembic, httpx, boto3 for storage ([the full stack](requests.md#how-it-is-built-the-backends-stack)) | standard; boto3's signed and multipart uploads were checked on R2 |
| database | **PostgreSQL 18**, the same major version locally as on the managed server | one server locally holding two databases, `quranp` and `jobline`, as in production |
| object storage | **Cloudflare R2** in production; **SeaweedFS with S3 authentication on**, locally and in CI | the same 14 upload checks pass on both, swapped by five settings: `S3_ENDPOINT`, `S3_REGION` (`auto` for R2), `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET` ([check](notes/2026-12-24-storage-compatibility.md)). Without authentication SeaweedFS accepts uploads R2 refuses. MinIO's free edition stopped publishing images in October 2025 and has since been archived. The R2 bucket `quranp-dev` exists for occasional real-storage tests |
| local running | Docker and Docker Compose | the same images locally and on the first server |
| audio | **ffmpeg, one exact version pinned** in every image that extracts | the extractor version is part of the audio hash: an unnoticed upgrade would make known audio look new |
| engine | PyTorch CPU and CUDA builds as conflicting extras with their own indexes (uv supports this); the model bundle manifest | one package for both machines without mixing builds |
| observability | OpenTelemetry SDKs (Go and Python), Prometheus format; on a development machine Grafana's all-in-one container (`grafana/otel-lgtm`: collector, Prometheus, Loki, Tempo, Grafana) | the standards Jobline promises; one container instead of five, and only when asked for. What production uses is a later choice |
| later, for the GPU side | Modal's Python SDK, profile `second` only | not needed to start |
| later, for hosting | Cloudflare in front of the API; **Tailscale** between the CPU nodes and Jobline ([0072](decisions.md#the-processor)) | only the API faces the internet |

**Deliberately not used:** Kubernetes, a monorepo build system (Bazel, Nx, Pants), Redis, RabbitMQ, and NATS until a kind needs it. A uv workspace, one Go module and a `justfile` do what this repository needs.

## Conventions

* **One command to start:** `just setup` once, then `just dev`. `just check` runs everything CI runs.
* **Secrets** never enter the repository or an image. Locally they come from an untracked `.env`, with `.env.example` committed; on servers from files only the program can read.
* **Images** are tagged with the commit they were built from.
* **Versions:** Jobline has its own version and change log; the public API is `/v1` and the result is format 1; the engine is version 0 with a build ID until launch.
* **Commits name explicit paths**, and the engine's rule holds here too: models and recordings are never committed.
* **AGENTS.md** says all of this in a form a coding agent follows, and points to these docs. It also says the design is an evolving baseline: when code shows a better way, change the code, the docs and a decisions line in the same change, with the reason ([0074](decisions.md#scope-and-way-of-working)).

## To verify when setting up

* ~~oapi-codegen's OpenAPI 3.1 support~~: checked on 2026-12-24 with version 2.9.0. It generates the types, the routes and the strict server interface from our two contracts. It doesn't check limits such as a longest length; the contract's own schemas do that.
* ~~That one `uv.lock` holds the engine's pinned versions together with the backend's~~: it does (2026-12-28).
