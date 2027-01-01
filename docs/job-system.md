# The job system (Jobline)

Our own system for all background work. **Jobline** is its working name; the final name is checked against existing projects before anyone outside sees it. We build it ourselves rather than adopt Hatchet or Temporal, and build it so that **another project can use it unchanged**: it knows nothing about quranp, and quranp is just its first user, with its own configuration. How quranp configures it is in [queues](queues.md).

## The rule that keeps it reusable

**Generic in shape, specific in features.**

* Every concept has a general name, and every rule is a setting or a small plug-in, not code about our domain.
* We build only the features quranp needs now. When another project needs something, it is added then, in the same general way.

## Its concepts

| concept | meaning | in quranp |
|---|---|---|
| **kind** | what a job does; each kind has its own rules | `process`, `extract`; later `email`, `push` |
| **family** | *processing*, placed with care; or *background*, taken directly | `process` is processing; the rest are background |
| **pool** | a group of workers and the queue that feeds them | `cpu` and `gpu` for processing; one per background kind |
| **slot** | room for one job on a worker | a *place*: an engine process, or a GPU of a Modal account |
| **dispatch** | `placed`: one placer, exact order, for scarce and costly pools. `direct`: the first free worker takes the oldest job | `process` placed; background kinds direct |
| **key** | the same key is the same job. Per kind: only join a running job, or also reuse a finished one | see [contracts/data](contracts/data.md#the-key-that-prevents-double-work) |
| **fairness key** | who takes turns: the key that has waited longest goes first, counted from its last turn or, if it never had one, from its oldest job | the turn key, usually a user |
| **size** | how big a job is, in a unit the project chooses | seconds of audio |
| **fit** | limits a worker declares, such as the largest size or a build; a job only goes where it fits | the longest recording; the current engine build |
| **overflow rule** | jobs of pool A may move to pool B when A is overwhelmed and B is idle, within a budget of size per time window. A moved job becomes a job of B | CPU to GPU ([queues](queues.md#moving-cpu-jobs-to-the-gpu)) |
| **warm hint** | a worker says it can start quickly; the placer prefers it | a Modal account that probably still has a container running |
| **progress and stall time** | workers send marks; no mark for that long means stuck | [queues](queues.md#time-limits) |
| **try policy** | how many tries, the waits between them, and whether a lost worker counts | [queues](queues.md#tries) |
| **expiry** | a job not started by then is dropped | notifications that are pointless when late |
| **pool unavailable** | no usable worker in a pool for longer than a grace period: whoever asked for it fails, with a reason, and nobody else | `gpu_unavailable`, `cpu_unavailable` ([queues](queues.md#if-no-worker-of-a-mode-can-work)) |
| **pool budget** | a spending limit per pool per time window, summed from the cost workers report with each attempt. When it is used up, new and waiting jobs fail with a reason, running ones finish, and nothing overflows into the pool | the `gpu` pool's daily limit: `gpu_daily_limit` ([queues](queues.md#the-daily-gpu-spending-limit)) |

## Its interfaces, all standard

| for | standard |
|---|---|
| its API and the worker protocol | HTTP and JSON, described in **OpenAPI 3.1**, so a client can be generated for any language ([contracts/job-system-api](contracts/job-system-api.md), [contracts/worker-protocol](contracts/worker-protocol.md)) |
| asking twice safely | job keys, and the holder every enqueue names ([0076](decisions.md#the-job-system)) |
| telling others about changes | webhooks in the **CloudEvents 1.0** format, signed as **Standard Webhooks** describes ([0078](decisions.md#the-job-system)), repeated until received |
| following one request through everything | **W3C Trace Context** (`traceparent`); traces with **OpenTelemetry** |
| metrics | **Prometheus** format, shown in Grafana |
| configuration | one file declaring kinds, pools and rules, checked against a schema at start |
| access | a key for each worker and each client, which can be withdrawn alone |
| health | `/healthz` (alive) and `/readyz` (200 only on the active copy with its database; a client's key also learns what each check found) |
| storage | **Postgres** as the source of truth, laid out the way proven Postgres queues are; numbered migrations |
| a broker, for kinds that need high throughput | **NATS JetStream**, switched on per kind when needed |

## How it is built: the way established systems do it

Postgres has known limits as a queue. The systems that run on it at scale (Hatchet v1, River, Solid Queue, PGMQ) work around them in the same ways, and we copy their answers ([research](../origin-docs/research/postgres-queues.md)).

| known limit | what we do | learned from |
|---|---|---|
| a busy queue table fills with dead rows and slows down | jobs are claimed from small tables that hold only what is waiting or running. Finished jobs move to history | Solid Queue, PGMQ |
| deleting old rows makes more dead rows | history and events are split into partitions by time. Old partitions are detached and archived whole, never deleted row by row | Hatchet, PGMQ |
| clean-up is held back by any long transaction | the queue's database runs nothing else: no reports, no chart queries. Monitoring tables are kept apart. Transactions are short; time limits for idle and slow statements are set | Hatchet, PlanetScale |
| many connections and polling | workers never connect to the database. Only the server does, with a small pool ([how many](#how-many-connections-it-takes)) | Hatchet v1 |
| one transaction for every small step | claims go in batches. Collecting marks, signs of life and completions, and writing them together every few milliseconds, comes when our load asks for it ([0080](decisions.md#the-job-system)) | Hatchet v1, River |
| `LISTEN/NOTIFY` puts commits in single file | not used. One copy of the server is active, holding all worker connections, so it knows when a job is added and wakes waiting workers in its own memory | Recall.ai's finding |
| bloated indexes | busy tables use growing numbers as row IDs, not random UUIDs (public IDs are unaffected). Autovacuum runs more often on queue tables; indexes are rebuilt without stopping when needed | Hatchet, River |
| a queue that slowly falls behind | dead rows, the oldest open transaction and the time a claim takes are measured, with alerts | PlanetScale |

**The mechanisms:**

| need | how |
|---|---|
| the same key is never two jobs | a unique index on the key |
| two workers never get the same job | the claim uses `FOR UPDATE SKIP LOCKED` on the small tables of waiting jobs |
| one active server, one placer | a Postgres advisory lock, on a connection that does nothing else. Spares wait for it and take over within seconds if the active one stops. A database that is only slow doesn't cost it the lock: it gives up after 10 s without an answer ([0106](decisions.md#the-job-system)). No job's safety rests on it ([0082](decisions.md#the-job-system)) |
| a waiting worker hears of new work at once | its `ask` is held open (long polling), and the active server wakes it in its own memory |
| who is next, however many wait | a list of the turns in line, `turn_waiting`, which the database keeps itself: a transaction notes the turns it changed, and at its very end looks at each of them once, all in one order. The placer reads the front of that list, and for a worker that refuses large jobs the front of each group of sizes it takes ([0102](decisions.md#the-job-system)) |
| a try later | the job's `next try at`; a failed try sets it further ahead each time. Until then the job isn't in line |
| what the time calls for | three looks, each in a loop of its own, every second: for silent workers, over connections that nothing else uses; for the time limits of the jobs workers have; for waiting jobs whose pool can't work or that expired. None waits for the others |
| a backlog that is to be told something | up to 200 jobs, or 500 holders, are settled in one transaction, and the next follow; fewer in each from when that took too long, until there is time to spare again. A job that more than 100 people hold is settled by itself, for 500 of them at a time. Events are read from the outbox 200 at a time, and 16 are on their way at once |
| a new layout while the version before works | what needs a lock that keeps others waiting is over in a moment, however many jobs there are; indexes are made while everybody goes on, and the turns of the jobs that were there before are filled in a few hundred at a time |
| a lost worker | its jobs go back to waiting after its signs of life stop. From then on its attempt is over: whatever it still reports about it is refused ([0077](decisions.md#the-job-system)) |

**One placer, for placed kinds.** Only the active server hands out placed jobs, one decision after another, whenever something changes: a job arrives, a slot asks for work, an attempt ends, a timer fires. Fair turns and the overflow budget are therefore exact, and there are no races between placers. One decision takes a few milliseconds; we expect a few jobs a second at most. **Direct kinds** don't use the placer: a worker asks for the kinds it serves and gets the oldest job whose time has come.

**When the server restarts,** everything is in its database. Running jobs go on, keep their results, and repeat their reports until the server answers. Only handing out new work pauses.

### How many connections it takes

Each copy of the server, active or spare, opens at most **8 connections** on a machine with up to 4 cores: 4 for its work, 3 that only the workers' signs of life, the look for silent workers and the check of keys use, and 1 that holds the lock. With more cores the 4 become as many as there are cores; `pool_max_conns` in the address of the database sets another number. `jobline migrate` takes 4 at most, for as long as it runs.

We plan one active copy and one spare. During an update both exist twice, which is 32, and 36 with the migration. The backend opens at most 20 for each of its processes, 15 for its own work and 5 for the relay that empties the outbox, also twice during an update, if its database lies on the same Postgres: 40. Together that is 76 of the 97 that Postgres leaves by default (`max_connections` is 100, and 3 are kept for its administrators). A third copy of the server still fits, with 92. A second process of the backend doesn't while an update runs: that would be 116, so raise `max_connections` before.

### A broker only where a kind needs it

Every kind has a **transport**: `postgres` (the default) or `broker`.

* **`postgres`** suits everything quranp has now, and is good for hundreds of jobs a second. Our expected load is far below that: 100,000 uploads a day is about 3.5 jobs a second on average, perhaps 35 at peaks.
* **`broker`:** waiting jobs live in NATS JetStream, and workers take them from there with acknowledgement and redelivery after a growing wait. Postgres then keeps only failures and counts per minute, so a flood of small jobs never touches the claim tables.
* **Workers don't change.** The worker library hides which transport a kind uses.
* **When to switch a kind:** it sustains more than about 100 jobs a second, or the queue database shows the signs above (load test M7 tells us our real limit). The likely first is push notifications on a social platform.
* **Why NATS JetStream:** one small program, one server is enough to start, written in Go like our server, with work queues, acknowledgement, redelivery and a Python client. RabbitMQ needs three nodes for high availability and is heavier to run; Kafka is far larger than we need; Redis streams are weaker on durability.

This is Hatchet's own path: Postgres only at first, and a broker added when throughput needs it.

## What is delivered

* **The server:** Go, one program and one container image. Several copies can run; one is active.
* **A Python worker library:** a worker only writes `handle(job, progress) -> result`. The library speaks the protocol: hello, ask, started, report, finish, bye. The CPU agent, the GPU worker and the background workers are all built on it.
* **A Python client library with transactional enqueue:** a project creates a job **inside its own database transaction**: `jobs.enqueue(tx, kind, key, holder, input)`. The library writes the job into a small outbox table in the project's own Postgres database, owned and created by the library, in the same transaction as the project's own change. A relay in the library delivers it, repeating until received; the key and the holder make repeats harmless. What one holder says about one job arrives in the order in which it was saved, so letting go never overtakes the asking; nothing else waits for anything, so one job that is refused holds up no other. So no project writes an outbox of its own for jobs. When nothing else is saved at the same moment, a plain API call with a key is enough.
* **Events out, with the outbox built in:** when a job changes state, the event is recorded with the change and delivered as a CloudEvents webhook until received. A receiver only has to handle a repeat harmlessly, for example by storing each event ID once.
* **A Modal runner:** a ready-made worker that runs each job as one call to any Modal function. It saves the call's ID, reads progress from Modal's queue, cancels, applies time limits, and holds back when the account is out of credit. Our GPU worker is this runner, pointed at our engine function ([processor](processor.md#gpu-workers-and-modal)).
* **Its own documentation and tests**, including the pretend worker and the kill tests ([operations](operations.md#testing)).

## What is a job, and what is not

**A job** is work that happens after the caller has had its answer and that **must not be lost, may fail and need another try, or should be visible**. Extraction, processing, e-mail and push notifications are all jobs. A single e-mail costs three small database writes and a few milliseconds; in return it survives a restart, is tried again when the provider fails, and shows up in the records.

| not a job | instead |
|---|---|
| work done inside a request in milliseconds (translating a result, checks, saving a record) | done there and then |
| events between our systems | stored with the change they report and repeated until received |
| a service's own timers (finding stuck jobs, rotating partitions, prefetching the next audio) | loops inside that service |
| things whose loss does no harm (metrics, logs, traces) | sent straight to their tools |

The test: if a server restarted at the wrong moment, would anyone miss this work? If yes, it is a job.

## Failed jobs and reruns

* A failed job keeps its kind, input, reason, attempts and time. Together they form **one list of failed jobs**, which can be filtered by kind, reason, pool and time.
* **Rerun** puts failed jobs back in their queue, one or many by filter, through the API. Their tries start again, and who reran them and when is recorded.
* There are no automatic reruns. A failure caused by the input itself simply fails again, cheaply.

quranp's failed *requests* sit on top of this ([requests](requests.md#failed-requests-and-reruns)).

## Notifications

Notifications are background jobs like any other. When the app needs them, our backend creates them in **the same running job system** as processing, with kinds and pools of their own. The job system knows nothing about users or messages.

* **A kind for each channel,** such as `push` and `email`. A background worker calls the provider: Firebase Cloud Messaging for push; Amazon SES, Postmark or Resend for e-mail. The provider handles delivery.
* **Their own pools,** so a flood of notifications never delays processing or extraction.
* **Never sent twice by asking twice.** The key is the notification, the recipient and the channel. If a worker dies after the provider accepted a message but before it reported back, the message can very rarely go out twice; that is acceptable here.
* **An expiry:** a "your captions are ready" push an hour late is pointless, so it is dropped if not started in time.
* **One job per batch, not per person:** a message for 10,000 people is 20 jobs of 500 recipients (Firebase sends to up to 500 devices in one call).
* **A broker when they get very frequent**, as above.

Events that tell our own backend about a request's progress are not notification jobs.

## Not built until a project needs it

Its own dashboard (Grafana and the API are enough), multi-step workflows, schedules, rate limits for outside services, more than one project in one deployment, and worker libraries in other languages.

**Each project runs its own copy with its own database.** quranp's backend and the processor are one project and share one copy, and so will any service split out of the backend later.

## Where it lives

`jobline/` in our repository ([layout](repository.md#jobline-the-job-system)). It imports nothing from quranp, which is checked automatically, and has its own versions and change log. When a second project uses it, it moves to a repository of its own without changes.

If its failure handling keeps producing bugs, a ready-made orchestrator is the way out ([research](../origin-docs/research/orchestrators.md)).
