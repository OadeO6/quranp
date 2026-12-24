# The systems and their services

The whole is made of **three systems** ([decision 0063](../decisions/0063-three-systems.md)). Each has one job, its own data, its own folder and its own versions, and can be changed, scaled or rewritten without touching the others ([decision 0047](../decisions/0047-modular-services.md)).

```
   caller: our own business backend, and nothing else
        │  "process file F on GPU, source S"            ▲ events: progress, result
        ▼                                               │
   ┌─────────────────────────────┐        ┌──────────────────────────┐
   │ QURANP SERVICES             │  jobs  │ JOB SYSTEM  ("Jobline")  │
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

| system | its one job | keeps |
|---|---|---|
| **quranp services**: one service, **requests** | the only door for callers. Leads each request through its steps and hands back the result | requests and their state; in the *files* module, files and audio identities ([files](files.md)); in the *translations* module, the translations made so far and the list of sources |
| **job system** ([job-system](job-system.md)) | all background work: the processing queues and who runs what, the queues of background jobs, failed jobs and reruns, and watching it all. Knows nothing about files, translations, the Quran or callers | jobs, attempts, events, workers |
| **processor** | runs the engine. Takes processing jobs from the job system and returns results. Knows nothing about requests, files, users or callers | nothing of its own beyond its build; results go to object storage |
| **background workers** | run background jobs. Extraction belongs to quranp's *files* module, which uses the engine's small audio package as a library (owner, 2026-12-23). E-mail and push will belong to the business backend | nothing |

**Modules inside *requests*.** *Files* and *translations* keep their own tables and talk to each other only through their functions, which automatic checks enforce. A module can become a service of its own when it needs a different language, its own scaling or its own releases. *Translations* is the likely first, when the social platform brings many viewers.

Monitoring reads from all of them ([monitoring](monitoring.md)).

## What can be plugged in

| | how |
|---|---|
| another **Modal account** | start a GPU worker with that account's key. It registers itself and begins asking for work |
| another **CPU server** | install the CPU agent, give it a key. The same |
| another **GPU provider**, or a GPU server of our own | write a worker for it that speaks the worker protocol. Nothing else changes |
| a new **engine version** | workers say which version they have; jobs name the version they need |
| another **translation source** | add it to the *translations* module |
| another **object storage** | anything compatible with S3 |
| an **alert channel** | one small sender for each (e-mail, Telegram, …), chosen when we build it |
| a new **kind of background job** | declare the kind in the job system and run a worker that serves it ([0059](../decisions/0059-all-background-work-is-jobs.md)) |

## How they talk

* **Asking** is a normal HTTP call.
* **Creating a job** uses the job system's client library inside *requests*' own transaction (transactional enqueue), so a request and its job are saved together or not at all ([consistency](consistency.md)).
* **Being told** ("this job is done") is an event. The job system stores it with the change that caused it and repeats it until it is received.
* **Asking the same thing twice is always safe.** It gives the same answer and starts nothing new. That is what makes a restart of anything harmless.
* **No system reads another's database.** What passes between them is in [service-contracts](../specs/service-contracts.md) and `contracts/` in the repository, so each can be written in any language.
* **No message broker running at first.** A broker (NATS JetStream) is switched on only for a kind of job that becomes very frequent ([0061](../decisions/0061-job-system-storage-and-broker.md)).

## Languages

| part | language | why |
|---|---|---|
| requests, with *files* and *translations* | Python, FastAPI | small and quick to change. *Files* must extract audio exactly as the engine's own code does, and *translations* is the engine's translation code |
| job system | **Go** server; Python client and worker libraries | the server runs without pause, holds many connections open and follows strict states. It touches neither the engine nor Modal ([0060](../decisions/0060-reusable-job-system.md)) |
| processor | Python | it is the engine. Modal apps can only be written in Python, and Modal's Go library is still in beta ([research](../research/modal.md)) |

The team is fine with Go, Python, Rust and TypeScript, so the choice is about fit:

* **Rust** would also suit the job system's server. Its extra speed and control over memory bring nothing here, because the server mostly waits, and Go is quicker to write and change.
* **TypeScript** has no natural place in these three systems. It is a good candidate for the business backend or an admin page later. A TypeScript client for the job system would be written then.
* **Two languages are enough for now.** Each further one needs its own tools, updates and people who know it.

## What this costs

Separate systems bring work of their own: more things to start and update, and calls between them that can fail. We keep that small:

* **three systems, and inside quranp one service**, until there is a reason for more;
* one repository, and one command that starts everything on a developer's machine;
* at first everything except the CPU nodes and Modal runs on one small server ([hosting](hosting.md));
* every call carries a W3C Trace Context (`traceparent`), the standard way to follow one request across systems, so one search shows its whole path.

Decisions: [0016](../decisions/0016-knowledge-points-one-way.md), [0047](../decisions/0047-modular-services.md), [0049](../decisions/0049-workers-plug-in.md), [0063](../decisions/0063-three-systems.md).
