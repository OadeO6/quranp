# 2026-12-23: the design board, one database per service, and kinds of job

## The board

The owner asked for a high-level picture of the system on a live Excalidraw board, to see what we are building and to make design decisions on it. The board `quranp-overview` shows:

* the callers;
* our services, the CPU servers and the Modal accounts;
* the data;
* the path of one request in six numbered steps;
* the decisions that shape the design, and the choices to revisit.

The board is a picture of these docs; the docs win where they differ.

## "What do you mean, one database per service?"

The board's wording could be read as four database servers. It means **one managed Postgres server with a separate database inside it for each service**. No service reads another's tables; monitoring reads through views made for it ([0044](../decisions/0044-monitor-from-job-records.md)). The board now says so. → [hosting](../design/hosting.md), [data](../specs/data.md)

## "Are requests, files, translations and jobs separate services?"

Yes, by [0048](../decisions/0048-four-services.md). Looking at the picture, engineering then challenged its own decision.

* The split that matters is *jobs* against the rest.
* *Requests*, *files* and *translations* are all Python, released together and small. Keeping them apart costs HTTP calls and stored events between them, and leaves half-done requests when a call fails.

The proposal is **two services at first**: *requests* holds files and translations as separate modules with their own tables, and *jobs* stays as it is. **Open:** it is waiting for the owner, because it touches the owner's wish for modular services ([0047](../decisions/0047-modular-services.md)). → [open-questions](../open-questions.md#challenges)

## "Isn't extracting audio just a normal background job?"

Engineering had argued that extraction is not a job in the CPU or GPU queues, and that remains true. It must not wait behind minute-long processing jobs or run on a paid GPU. It must also finish before processing is queued, because "never process twice" needs the audio hash.

The owner's answer:

> "of course there are various types of job and the CPU and GPU are just two major ones … just kind of unique as they require specific requirements. There are other standard jobs too, like the extraction, email sending in the future, notification etc."

The owner is right. The earlier design had made extraction a special case ("background processes beside the door"), with no tries, records or monitoring, and nowhere for later kinds of work to go.

What came out of it, [0059](../decisions/0059-all-background-work-is-jobs.md):

* **Every piece of background work is a job with a kind**, kept by *jobs* with the same states, attempts, events and times.
* **Processing** keeps its placer, lanes, turns, moves and marks.
* **Standard jobs** (`extract` first) have a queue per kind and are taken directly by standard workers on our side. They never wait behind processing, and the placer isn't involved.
* **The same key rule holds:** an `extract` job's key is the file hash plus the extractor version.

→ [jobs-service](../design/jobs-service.md#kinds-of-job), [worker protocol](../specs/worker-protocol.md)

## "Why are we building everything ourselves?"

The owner asked why we write the queue, dispatcher and orchestrator ourselves instead of using an existing technology. The honest answer was in two parts:

* **The recorded reason** ([0017](../decisions/0017-postgres-for-jobs-and-queues.md)) was that our rules (modes, moves, fair turns, Modal credit) don't fit simple queues, and that Temporal was a lot to run for one-step jobs.
* **That comparison was incomplete.** It left out Postgres-based orchestrators such as Hatchet, and Temporal's priority and fairness, generally available since May 2026.

Checked that day ([research](../research/orchestrators.md)): both cover nearly all of the generic machinery and most of our rules. Engineering now proposes Hatchet, keeping only our own policy on top. **Open:** waiting for the owner. → [open-questions](../open-questions.md#challenges)

## "Do we really have to use Hatchet? And what about simple jobs like e-mail and notifications?"

* **No, we don't have to.** Hatchet would save writing the generic failure handling. At our volume our own design is sound, needs no new system to run, and fits our rules exactly.
* **Simple jobs never need it.** A provider does the hard part of e-mail and push notifications (SES, Postmark or Resend; Firebase Cloud Messaging). Our job is one API call with tries. These jobs mostly belong to the business backend.

Engineering recommended our own design by default, with a Hatchet trial as an option only.

## "If we build our own, can we build it in a standard way, to use it in other projects?"

The owner chose to build our own, and asked that the investment be reusable. What came out of it ([0060](../decisions/0060-reusable-job-system.md), [job-system](../design/job-system.md)):

* **general concepts:** kind, pool, slot, dispatch, key, priority class, fairness key, size, fit, overflow rule, warm hint;
* **rules as settings;**
* **standard interfaces:** OpenAPI, Idempotency-Key, CloudEvents, W3C Trace Context, OpenTelemetry, Prometheus;
* **Postgres only;**
* **what we deliver:** a Python worker library and a Modal runner;
* **its own folder,** importing nothing from quranp.

The rule: **generic in shape, specific in features**. Only what quranp needs now is built, but in general terms. The Hatchet trial was dropped.

## "A system of its own; Postgres has limits; build on something established"

The owner asked three things:

* that the job system be named as a system of its own, which quranp plugs into;
* to consider Postgres's limits at high traffic, perhaps mixing in a standard queue, a lightweight one for ordinary jobs;
* to study how Hatchet is built and how such systems work around Postgres's limits, so that ours is built on something established.

Findings ([research](../research/postgres-queues.md)):

* **Hatchet stays on Postgres.** Its first version failed exactly as warned: workers polling with `SKIP LOCKED`, five transactions per task, CPU spikes feeding on each other. Version 1 fixed it with partitions, buffered batch writes, monitoring kept apart from the queue, no workers in the database, and growing-number IDs. RabbitMQ is optional, for higher throughput. Postgres alone does "hundreds of tasks/sec per engine instance".
* **River, Solid Queue, PGMQ and PlanetScale's advice** agree on the same measures.

Outcome ([0061](../decisions/0061-job-system-storage-and-broker.md)):

* Postgres stays the source of truth, built the proven way. The earlier sketch's `LISTEN/NOTIFY` and simple polling are dropped.
* Each kind has a transport, and NATS JetStream is the lightweight broker for kinds that become very frequent, such as viewer notifications. It is not run until a kind needs it.
* The load test M7 tells us where the limit is.
* The name is the owner's to choose.

## "So we are not attaching anything like Redis or RabbitMQ?" and "Will notification jobs use this system too?"

* **At launch nothing is attached.** The system is Postgres, object storage, our services and the workers. NATS JetStream is added for a kind only when that kind gets very frequent. Nothing in the design needs Redis; the first likely use is caching captions for the social platform's viewers, later.
* **Yes, notifications are standard jobs.** The business backend creates them, a kind for each channel runs in its own pools, and providers do the delivery. They get a key against repeats, an expiry, and one job per batch of recipients. They switch to the broker when they become very frequent. → [job-system](../design/job-system.md#using-it-for-notifications)

## "So every background task goes through it, even small ones like e-mail?"

Yes, for work that must not be lost, may need another try, or should be visible: e-mail and push are included. A job costs three small writes; in return it survives restarts and is tried again. Not jobs: work inside a request, events between our services, a service's own timers, and metrics and logs. The test is whether anyone would miss the work if a server restarted at the wrong moment. → [job-system](../design/job-system.md#what-is-a-job-and-what-is-not)

## "Are we going to avoid the dual-write issue?"

Yes. The pieces were already in the design but scattered and unnamed: the `to_send` table, "asking twice is safe", attempt paths. They are now one page ([consistency](../design/consistency.md)) with four rules:

1. one transaction with an outbox;
2. idempotent receivers;
3. large files first, then the pointer;
4. for outside systems that can't be asked twice safely, record the intent first and keep the worst case to one bounded duplicate.

It goes through every place in the system where two things are written, including the NATS broker and the Modal call. The Modal case remains the known, bounded gap: one job's GPU time.

## "Would I still need the outbox pattern with our own system?"

The two writes still have to be tied together, but no service writes an outbox by hand:

* **Creating a job:** the job system's client library offers **transactional enqueue**. The job is written to a library-owned outbox table in the caller's own database, in the caller's own transaction, and a relay in the library delivers it. River's main selling point is the same idea.
* **Hearing about a job:** the job system's events come from its built-in outbox. The receiver only handles repeats.
* **A plain API call with a key** is enough when nothing else is saved at the same moment.

This also makes the job system more useful to other projects. → [job-system](../design/job-system.md#what-is-delivered), [consistency](../design/consistency.md)

## Grilling the design, round 1

Engineering put ten open or never-confirmed points to the owner, each with a recommendation.

* **Where the job system's code lives:** the owner added: "don't forget that it is at least two systems of its own; we are going to have a worker node or processor or something like that". So the job system is not the only system apart from quranp's services: the part that runs the engine is one too. Its name and borders go to round 2.
* **GPU when no account can work:** the owner rejected the fallback to CPU. "It should just fail with a clear error." → [0062](../decisions/0062-no-gpu-means-a-clear-failure.md). Engineering filled in the details, consistent with the owner's earlier answer Q8 (when busy, queue):
  * *busy* still means wait;
  * *can't work* means no usable GPU worker for longer than a 2-minute grace period;
  * running jobs carry on.
* **Not yet answered:** who calls the API, two services or four, the name, reuse across users, strict idle, the words job, notification and event, background requests, one job system for processing and the business backend.

## Grilling the design, round 2

* **Three systems** ([0063](../decisions/0063-three-systems.md)):
  * quranp's **requests** service, with *files* and *translations* as modules;
  * **the job system**, working name **Jobline**;
  * **the processor**, which runs the engine.

  "Worker node" was not adopted as a word, because "node" already means one of our CPU servers.
* **No worker of the chosen mode can work → a clear failure, for CPU too.** The owner added: "we should have a place to record all the failed processing so we can potentially rerun them later" → [0064](../decisions/0064-failed-jobs-kept-for-rerun.md). Reruns are by hand for now.
* **Words.** The owner rejected engineering's three-word proposal: "there are only two things: normal background jobs, like notification, email etc., just like a normal codebase can have, and special jobs, which are our processing stuff." The glossary now has **processing job** and **background job**; "standard job" and "task" are to be avoided. A clash came out of it: the lane called "background" (nobody waiting). It goes to round 3.
* **Yes to the rest:**
  * only our own backend calls;
  * results are reused across users;
  * CPU jobs move only when the GPU side is strictly idle;
  * a caller may mark a request as not urgent. The API already had this field, so the question had been needless;
  * one running job system for processing and the business backend.

## Grilling the design, round 3

* **The "background" lane versus "background job":** engineering proposed renaming the lane to "bulk". The owner: "I don't understand where this waiting and bulk comes from, and I'm not sure it is necessary." So the question becomes whether lanes are needed at all. It goes to round 4.
* **A rerun and the failed request:** the owner found the two options too complicated: "a processing request was made, but error: GPU mode is currently unavailable, or CPU mode, or anything, and basically there is no result yet, and it got stored somewhere as a failed processing attempt." Recorded that way ([0064](../decisions/0064-failed-jobs-kept-for-rerun.md)): a failed request has no result and is kept until it is rerun; a rerun runs it again with the usual events.
* **Who reruns:** "there should be an endpoint … to access failed processing requests and also rerun one, or rerun everything". No user roles yet: "we want the fundamental key stuff to work first." The endpoints are now in [processing-api](../specs/processing-api.md).
* **Extraction** belongs to quranp's *files* module.

## Grilling the design, round 4

* **Lanes:** engineering explained that lanes were its own idea (0019). Old results are redone when next asked for, and fair turns already stop a batch from blocking people, so lanes add little. The owner: "let's drop it." → [0065](../decisions/0065-no-lanes.md). The `background` API field went with them.
* **Found while doing it:** two leftovers from before [0062](../decisions/0062-no-gpu-means-a-clear-failure.md) had been missed when it was recorded: the API's `if_gpu_unavailable` choice and "go to CPU (default), or wait" in the interface page. Both are removed, as is "falling back to CPU" in the testing page.
* **Still open:** the mode of a rerun.

## Grilling the design, round 5

* **Deleting a user's video when results are shared:** "no deletion for now". The store requirement and engineering's proposal are kept in [later](../later.md#deleting-a-users-data), as something needed before the apps launch.
* **The mode of a rerun:** the owner accepted the recommendation. A rerun uses the request's own mode, unless the rerun call names another.

## A mistake in the record

In the answer about simple jobs, engineering said the docs had already been updated: the challenge, a note on e-mail providers, and this record. They had not been. The updates were made in the next step, and the owner was told.

## Also fixed

`design/orchestration.md` still said that a Modal container "checks in" before starting work. That came from the rejected design 0054. It now matches [0057](../decisions/0057-gpu-workers-on-our-side.md): the GPU worker saves each call's ID and cancels unwanted calls, and the container never contacts our services.

## Still open

* Two services or four: waiting for the owner.
* Hatchet instead of our own: settled, we build our own and make it reusable (0060).
* Q3, strict idle for moves: unchanged.
