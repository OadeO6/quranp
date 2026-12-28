# Architecture

![overview](diagrams/overview.png)

## Three systems

Each has one job, its own data, its own folder and its own versions. Each can be changed, scaled or rewritten without touching the others.

```
   front end (our mobile app first; later outside clients)
        │  HTTPS /v1 with a guest token                 │ files: straight to object
        │  "process file F on GPU, source S"            │ storage by a signed link
        ▼  ▲ state and progress, by asking             ▼ (the main path)
   ┌─────────────────────────────┐        ┌──────────────────────────┐
   │ QURANP BACKEND              │  jobs  │ JOB SYSTEM  ("Jobline")  │
   │ requests, the only door     │ ─────► │ all background work      │
   │  ├─ files module            │ ◄───── │ queues, placer, records  │
   │  └─ translations module     │ events │ reusable elsewhere       │
   └─────────────────────────────┘        └──────────────────────────┘
                                                ▲ ask · report · finish
                                   ┌────────────┴─────────────┐
                                   │ PROCESSOR                │
                                   │ the engine; CPU agents   │
                                   │ on nodes; GPU workers →  │
                                   │ our Modal function       │
                                   └──────────────────────────┘
```

| system | its one job | keeps | knows nothing about |
|---|---|---|---|
| **quranp services**: one service, *requests* ([requests](requests.md)) | **our main backend for now** ([0067](decisions.md#the-three-systems)): the only door for the front end and other callers. Leads each request through its steps and hands back the result. Business logic is added here when designed | requests and their state. In *files*: files and audio identities. In *translations*: the translations made so far and the list of sources | how jobs are handed out, machines, Modal |
| **job system**, Jobline ([job-system](job-system.md)) | all background work: the processing queues and who runs what, the queues of background jobs, failed jobs and reruns, and the records of it all | jobs, attempts, events, workers | files, translations, the Quran, callers |
| **processor** ([processor](processor.md), [engine](engine.md)) | runs the engine. Takes processing jobs from the job system and returns results | nothing of its own beyond its build. Results go to object storage | requests, files, users, callers |

**Background workers** run background jobs. `extract` belongs to the *files* module, which uses the engine's small audio package as a library. E-mail and push notifications, when the app needs them, are background jobs of this same backend, in the same running job system ([job-system](job-system.md#notifications)).

**Modules inside *requests*.** *Files* and *translations* keep their own tables and use each other only through their functions, which automatic checks enforce. A module can become a service of its own when it needs a different language, its own scaling or its own releases. *Translations* is the likely first, if the social platform brings many viewers.

## What kind of architecture this is

| level | style | what it means here |
|---|---|---|
| the repository | **a monorepo** | one repository for every system, in two languages, without a monorepo build tool: a uv workspace, one Go module and a `justfile` ([repository](repository.md)). Each program is built and deployed on its own. Jobline lives here as a guest that can leave unchanged |
| the backend | **a modular monolith** | one service, deployed as one program (plus the extract worker, started from the same code), made of modules with hard borders: each has its own Postgres schema and is reached only through its `service.py`. Business logic joins as another module. A module can become a service when the full app shows the need ([0067](decisions.md#the-three-systems)) |
| inside each module | **layers per module** | service (owns the transaction), rules, store, tables ([repository](repository.md#backend-the-main-backend)). The layers sit inside each module, not across the backend, so a module can leave with all of its layers and no shared layer ties the modules together |
| the system as a whole | **the monolith and two separate systems** | Jobline and the processor are separate programs with their own data and their own release pace, reached only through their APIs. So it is neither one monolith nor microservices: a modular monolith where the domain lives, and separate systems where the work is different in kind (handing out jobs; running the engine on other machines) |

## From request to result

There are only **two real pieces of work**:

| | **processing** | **translation** |
|---|---|---|
| what it does | listens to the audio; finds the recited words, their times, and where captions begin and end | writes the text of one source under those captions |
| needs the audio | yes | no |
| takes | seconds on a GPU, a minute or more on a CPU (F3) | well under a second once the source is loaded (F26) |
| done | once per audio and options | once per processing result and source |
| waits in a queue | yes, CPU or GPU | no: done inside the request |

Processing is **one piece**. It finishes or starts again from the beginning; it can't be paused or continued halfway. The steps it reports exist only to show progress. Everything else is short bookkeeping around these two.

1. The front end **registers a file**, uploads it straight to object storage with the signed link it got (or, for a small file, through the API), and confirms it. Then it **asks for processing**: our file ID, CPU or GPU, the sources (or none, for the default). Its guest token says who is asking, which is also the turn key ([requests](requests.md#uploads)).
2. *Files* finds out **which audio this is**. The first time, an `extract` job extracts the working audio and identifies it (0.4 s for a one-minute video, F31). This happens before processing is queued, so a GPU is never started only to find that we already have the result.
3. *Requests* asks the job system to **process that audio**, with a key made from the audio and its options. The answer is one of three: *already done* (here is the result), *already running* (you will hear), or *queued*.
4. A **worker** of the processor takes the job, processes the audio, reports progress, stores the result, and reports it.
5. *Requests* hears that the job is done and has *translations* make the **text from each source**.
6. The request is **done**. The front end sees it the next time it asks.

Asking later for another source repeats only step 5. With `force`, step 3 processes again, and the older result is kept for comparison.

**Two requests for the same audio** share one job, and each keeps its own sources. If one asks for GPU while the job still waits in the CPU queue, the job moves to the GPU queue, unless the GPU can't work: then only that request fails ([0089](decisions.md#the-job-system)). If one is cancelled, the job goes on for the other.

**When something dies**, see [operations](operations.md#when-things-fail). In short: a worker that dies loses its attempt and the job starts again elsewhere; a service that restarts carries on from its records; a job that runs twice keeps the first result.

## How they talk

* **The front end** talks only to *requests*, over HTTPS with its guest token, and follows a request by asking for it. Its files go straight to object storage through signed links.
* **Asking** is a normal HTTP call, described in OpenAPI.
* **Creating a job** uses the job system's client library inside *requests*' own database transaction (transactional enqueue), so a request and its job are saved together or not at all ([consistency](consistency.md)).
* **Being told** ("this job is done") is an event. Its sender stores it with the change that caused it and repeats it until it is received.
* **Asking the same thing twice is always safe.** It gives the same answer and starts nothing new. That is what makes a restart of anything harmless.
* **No system reads another's database.** What passes between them is described in the [API](contracts/api.md), the [job system API](contracts/job-system-api.md) and the [worker protocol](contracts/worker-protocol.md), with schemas and example messages in `contracts/` in the repository, so each can be written in any language.
* **Every call and event carries a W3C Trace Context** (`traceparent`), so one search shows a request's whole path.
* **No message broker runs at first.** A broker (NATS JetStream) is switched on only for a kind of job that becomes very frequent ([job-system](job-system.md#a-broker-only-where-a-kind-needs-it)).

## What can be plugged in

| | how |
|---|---|
| another **Modal account** | deploy our function to it, start a GPU worker with that account's key. It registers itself and begins asking for work |
| another **CPU server** | install the CPU agent and the engine, give it a key. The same |
| another **GPU provider**, or a GPU server of our own | write a worker for it that speaks the [worker protocol](contracts/worker-protocol.md). Nothing else changes |
| a new **engine build** | workers say which build they run; only the current build gets work ([processor](processor.md#releasing-a-new-engine-build)) |
| another **translation source** | add it to the *translations* module |
| another **object storage** | anything compatible with S3 |
| an **alert channel** | one small sender for each, chosen when we build it |
| a new **kind of background job** | declare the kind in the job system's configuration and run a worker that serves it |

## Languages

| part | language | why |
|---|---|---|
| *requests*, with *files* and *translations* | Python, FastAPI | small and quick to change. *Files* must extract audio exactly as the engine does, and *translations* is the engine's translation code |
| job system | **Go** server; Python client and worker libraries | the server runs without pause, holds many connections open and follows strict states. It touches neither the engine nor Modal |
| processor | Python | it is the engine. Modal functions are written in Python |

The team is fine with Go, Python, Rust and TypeScript. Rust would also suit the job system, but the server mostly waits, and Go is quicker to write and change. TypeScript has no natural place in these three systems; it may suit a web front end or an admin page later. Two languages are enough for now.

## The repository

One repository, with strict borders. The full layout, the tools and the conventions are in [repository](repository.md); in short: `backend/`, `jobline/` and `processor/` are the three systems, `engine/` is shared by two of them, `contracts/` holds what they exchange, and `config/`, `checks/`, `deploy/`, `cli/` and `tools/` serve them all.

* **The three systems never use each other's code.** They share only `contracts/`, Jobline's client and worker libraries, and the engine package in its light sizes. All of this is checked automatically.
* **`jobline/` imports nothing from the rest.** It has its own versions and change log, and moves to a repository of its own, unchanged, when a second project uses it.
* **The engine is installed in three sizes:** `engine.audio` (extract and identify audio; ffmpeg only) for *files*; `engine.translate` (no speech models) for *translations*; the whole engine for the workers.
* **Not in the repository:** the models and data (one bundle in object storage, with a list of contents and a checksum that is part of the build), the test recordings (outside git, as today), and secrets.
* **On a developer's machine,** one command starts *requests*, the job system, a database, a local stand-in for object storage and a pretend worker. No models, GPU or Modal account are needed to work on anything but the engine.
