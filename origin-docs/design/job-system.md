# The job system: our own, reusable in other projects

We build the job system ourselves ([0060](../decisions/0060-reusable-job-system.md)). It is **a system of its own, with a name of its own**: working name **Jobline**, with the final name to be checked against existing projects before anyone outside sees it. quranp plugs into it, and so does the processor ([0063](../decisions/0063-three-systems.md)). Because we invest in it, it is built so that **another project can use it unchanged**: it knows nothing about quranp, and quranp is just its first user, with its own configuration.

This page is the job system in general terms. How quranp uses it is in [jobs-service](jobs-service.md), and the table below translates between the two.

## The rule that keeps it reusable

**Generic in shape, specific in features.**

* Every concept has a general name, and every rule is a setting or a small plug-in, not code about our domain.
* We only build the features quranp needs now. Nothing is added "because another project might want it". When a second project needs something, it is added then, in the same general way.

## Its concepts, and what quranp makes of them

| concept | meaning | quranp |
|---|---|---|
| **kind** | what a job does; each kind has its own rules | `process`, `extract`; later others |
| **pool** | a group of workers and the queue that feeds them | `cpu` and `gpu` for processing; one per background kind |
| **slot** | room for one job on a worker | an engine process; a GPU in a Modal account |
| **dispatch** | `placed`: one placer, exact order, for scarce and costly pools. `direct`: the first free worker takes the oldest job, for cheap kinds | `process` placed; `extract` direct |
| **key** | the same key is the same job; per kind: join a running one, reuse a finished one, or neither | audio hash + options + lowest accepted version; file hash + extractor version |
| **fairness key** | who takes turns inside a class: the key served longest ago goes first | the turn key, e.g. a user |
| **size** | how big a job is, in a unit the project chooses | seconds of audio |
| **fit** | limits a worker declares, such as the largest size or a version; a job only goes where it fits | the longest recording; the engine build |
| **overflow rule** | jobs of pool A may move to pool B when A is overwhelmed and B is idle, within a budget of size per time window. A moved job becomes a job of pool B | CPU to GPU: wait over 5 min, GPU fully idle, at most 20 min of audio in any 60 min ([cpu-to-gpu-moves](cpu-to-gpu-moves.md)) |
| **warm hint** | a worker says it can start quickly; the placer prefers it | a Modal account that probably still has a container running |
| **progress and stall time** | workers send marks; no mark for that long means stuck | a mark every ~15 s; stuck after 2 min |
| **try policy** | how many tries, the waits between them, and whether a lost worker counts | 2 for `process`; 3 with growing waits for `extract` |

Owner question Q3 becomes one setting of the overflow rule: B "fully idle", or B "has nothing waiting".

## Its interfaces, all standard

| for | standard |
|---|---|
| its API and the worker protocol | HTTP and JSON, described in **OpenAPI 3.1**, so a client can be generated for any language |
| asking twice safely | the `Idempotency-Key` header |
| telling others about changes | webhooks in the **CloudEvents 1.0** format, signed, repeated until received |
| following one request through everything | **W3C Trace Context** (`traceparent`), instead of a number of our own; traces with **OpenTelemetry** |
| metrics | **Prometheus** format, shown in Grafana |
| configuration | one file declaring kinds, pools and rules, checked against a schema when it starts |
| access | a key for each worker and each client, which can be withdrawn alone |
| health | `/healthz` and `/readyz` |
| storage | **Postgres** as the source of truth, laid out the way proven Postgres queues are; numbered migrations |
| a broker, for kinds that need high throughput | **NATS JetStream**, switched on per kind when needed (below) |

## How it is built: the way established systems do it

Postgres has known limits as a queue, and the systems that run on it at scale work around them in the same ways ([research](../research/postgres-queues.md), [0061](../decisions/0061-job-system-storage-and-broker.md)). We copy their answers instead of finding the problems ourselves.

| known limit | what we do | learned from |
|---|---|---|
| a busy queue table fills with dead rows and slows down | jobs are claimed from small tables that hold only what is waiting or running. Finished jobs move to history | Solid Queue, PGMQ |
| deleting old rows makes more dead rows | history and events are split into partitions by time. Old partitions are detached and archived whole, never deleted row by row | Hatchet, PGMQ |
| clean-up is held back by any long transaction | the queue's database runs nothing else: no reports, no chart queries. Monitoring tables are kept apart and can move to another database. Transactions are short, and time limits for idle and slow statements are set | Hatchet, PlanetScale |
| many connections and polling | workers never connect to the database. Only the server does, with a small pool | Hatchet v1 |
| one transaction for every small step | the server collects progress marks, signs of life and events, and writes them together every few milliseconds. Claims and completions go in batches | Hatchet v1, River |
| `LISTEN/NOTIFY` puts commits in single file | not used. One copy of the server is active and holds all worker connections, so it knows when a job is added and wakes waiting workers in its own memory. Spares wait for its lock | Recall.ai's finding |
| bloated indexes | busy tables use growing numbers as row IDs, not random UUIDs (our public IDs are unaffected). Autovacuum runs more often on queue tables, and indexes are rebuilt without stopping when needed | Hatchet, River |
| a queue that slowly falls behind | dead rows, the oldest open transaction and the time a claim takes are measured, with alerts | PlanetScale |

### A broker only where a kind needs it

Every kind has a **transport**: `postgres` (the default) or `broker`.

* **`postgres`:** as above. It suits everything quranp has now, `process` and `extract`, and is good for hundreds of jobs a second.
* **`broker`:** waiting jobs live in **NATS JetStream**, and workers take them from there, with acknowledgement and redelivery after a growing wait. Postgres then keeps only failures and counts per minute, not one row per job, so a flood of small jobs never touches the claim tables.
* **Workers don't change.** The Python worker library hides which transport a kind uses.
* **When to switch a kind:** when it sustains more than about 100 jobs a second, or when the queue database shows the signs above. The likely first is push notifications to viewers on the social platform.
* **Why NATS JetStream:** one small program, and one server is enough to start. It is written in Go like our server, has work queues with acknowledgement and redelivery, and has a Python client. RabbitMQ has richer job features but needs three nodes for high availability and is heavier to run. Kafka is far larger than we need. Redis streams are weaker on durability.

This is Hatchet's own path: Postgres only at first, and a broker added when throughput needs it.

## What is delivered

* **The server:** Go, one program and one container image. Several copies can run; one holds the placer's lock.
* **A worker library for Python:** a worker only writes `handle(job, progress) -> result`. The library speaks the protocol: hello, ask, signs of life, marks, stop, finish, bye. The CPU agent, GPU worker and background worker are all built on it.
* **A client library for Python, with transactional enqueue:** a project creates a job *inside its own database transaction*, `jobs.enqueue(tx, kind, key, input)`. The library writes the job into a small outbox table in the project's own database, owned and created by the library, in the same transaction as the project's own change. A relay in the library then delivers it to the job system, repeating until received; the job key makes repeats harmless. So **no project writes an outbox of its own**: either both its change and its job happen, or neither does. The project's database must be Postgres. When nothing else is saved at the same moment, a plain API call with a key is enough.
* **Events out, with the outbox built in:** when a job changes state, the job system records the event with the change and delivers it as a CloudEvents webhook until it is received. A receiver only has to handle a repeat harmlessly, for example by storing each event ID once.
* **A Modal runner:** a ready-made worker that runs each job as one call to *any* Modal function. It saves the call's ID, reads marks from Modal's queue, cancels, applies time limits and holds back when the account is out of credit. Our GPU worker is this runner, pointed at our engine function.
* **Its own documentation and tests**, including the pretend worker and the kill tests ([testing](testing.md)).

## What is a job, and what is not

**A job** is work that happens after the caller has had its answer and that **must not be lost, may fail and need another try, or should be visible**. Extraction, processing, e-mail and push notifications are all jobs. A single e-mail costs three small database writes and a few milliseconds. In return it survives a restart, is tried again when the provider fails, and shows up in the records.

**Not a job:**

| | instead |
|---|---|
| work done inside a request in milliseconds (translating a result, checks, saving a record) | done there and then |
| events between our own services | stored with the change they report and repeated until received ([services](services.md)) |
| a service's own timers (finding stuck jobs, rotating partitions, a worker fetching the next audio early) | loops inside that service |
| things whose loss does no harm (metrics, logs, traces) | sent straight to their tools (Prometheus, OpenTelemetry) |

The test: if a server restarted at the wrong moment, would anyone miss this work? If yes, it is a job.

## Failed jobs and reruns

Nothing that failed is thrown away ([0064](../decisions/0064-failed-jobs-kept-for-rerun.md)).

* A failed job keeps its kind, input, reason, attempts and time. Together they form one **list of failed jobs**, which can be filtered by kind, reason, pool and time.
* **Rerun** puts failed jobs back in their queue, one or many by filter. Their tries start again, and who reran them and when is recorded.
* Reruns are asked for through the job system's API, one, many or all. There are no automatic reruns for now. A failure caused by the input itself simply fails again, cheaply.

## Using it for notifications

Notifications are background jobs like any other ([0059](../decisions/0059-all-background-work-is-jobs.md)). The business backend creates them in **the same running job system** as processing, with kinds and pools of its own (owner, 2026-12-23). The job system knows nothing about users or messages.

* **A kind for each channel,** such as `push` and `email`. A background worker calls the provider: Firebase Cloud Messaging for push, and Amazon SES, Postmark or Resend for e-mail. The provider handles delivery.
* **Their own pools,** so a flood of notifications never delays processing or extraction.
* **Never sent twice by asking twice.** The key is the notification, the recipient and the channel, so the same key is the same job. If a worker dies after the provider accepted a message but before it reported back, the message can very rarely go out twice. That is acceptable for notifications.
* **An expiry.** A "your captions are ready" push that is an hour late is pointless, so the job is dropped if it hasn't started in time.
* **One job per batch, not per person.** A message for 10,000 people is 20 jobs of 500 recipients each (Firebase sends to up to 500 devices in one call), which keeps them on Postgres much longer.
* **A broker when they get very frequent.** When a notification kind passes about 100 jobs a second, it switches to NATS JetStream ([0061](../decisions/0061-job-system-storage-and-broker.md)). Providers' own sending limits are when "rate limits for outside services" gets built.

Events that tell our own backend about a request's progress are not notification jobs. They are stored together with the change they report and repeated until received ([services](services.md)).

## Not built until a project needs it

Its own dashboard (Grafana and the API are enough), multi-step workflows, schedules, rate limits for outside services, more than one project in one deployment, and worker libraries in other languages.

**For now, each project runs its own copy with its own database.** quranp's services, the processor and our business backend are one project, so they share one copy.

## Where it lives

The folder `jobsystem/` in our repository. It imports nothing from quranp, which is checked automatically ([repository](repository.md)). It has its own version numbers and change log. When a second project uses it, it moves to a repository of its own without changes.
