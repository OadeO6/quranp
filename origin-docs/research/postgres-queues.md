# Postgres as a job queue: its limits, and how established systems work around them

*Research, 2026-12-23. Prompted by the owner: "it might be difficult to plainly use Postgres due to Postgres limitations … look at how Hatchet is built and investigate how systems like this handle the Postgres limit and their workaround; it would be better if we are building our system on something established."*

## The limits

| limit | what happens |
|---|---|
| **dead rows** | every update or delete of a job leaves a dead copy of the row. A queue table is the worst case, because its rows change all the time |
| **clean-up held back** | Postgres can't remove dead rows while *any* transaction that might still see them is open, including an unrelated long query elsewhere in the database. Queue look-ups then wade through dead rows, slow down, and fall further behind. PlanetScale (April 2026, Postgres 18): at 800 jobs/s with three overlapping 2-minute reports, the backlog reached 155,000 jobs and claims took 300 ms+, a "death spiral" |
| **`SKIP LOCKED`** | it stops workers blocking each other, but not the dead rows. Under heavy load many workers scan past the same locked rows |
| **`LISTEN/NOTIFY`** | a NOTIFY takes a lock for the whole database cluster when its transaction commits, which puts all such commits in single file (Recall.ai, 2025). Whether Postgres 19 removes the bottleneck is disputed |
| **connections and polling** | each worker polling the database directly costs a connection and a query every few seconds. Hatchet's first version did this, and with many workers and a backlog the CPU spikes fed on each other |

## How Hatchet is built (version 1)

* **Postgres is the source of truth.** The founders considered ClickHouse and Kafka and stayed with Postgres.
* **Its first version failed in exactly the way above.** Workers polled a tasks table with `SKIP LOCKED`. Each task cost at least 5 transactions, so bursts above 5,000 tasks/s meant about 25,000 transactions/s. In their words: "a simple Postgres queue utilizing FOR UPDATE SKIP LOCKED doesn't cut it at this scale."
* **What version 1 changed:**
  * **workers never touch the database**: they hold a two-way gRPC connection to the engine, and only the engine talks to Postgres;
  * **reads and writes are buffered** and sent together, about every 10 ms;
  * **tables over time are split by date (range partitions)**, and task events are split by hash;
  * **monitoring tables are kept apart from the queue**, in their own schema, so they can move to another database;
  * **plain growing numbers instead of random UUIDs** on busy tables, because UUIDs bloated indexes and made batch deletes slow;
  * **heavy use of triggers.**
* **A message broker (RabbitMQ) is optional.** It is used "for internal-service messages for higher throughput deployments". Hatchet's advice is to start with Postgres only and add it when throughput needs it.
* **Scale, per its documentation:** "PostgreSQL-only deployments often handle hundreds of tasks/sec per engine instance". With tuning and sharding it reaches "the high tens of thousands of tasks/sec". It is not meant for sustaining 10,000+ tasks/s without sharding. Production use was claimed at over 20,000 tasks a minute.

## The same lessons in other established systems

| system | what it does about the limits |
|---|---|
| **River** (Go, Postgres) | one producer per process claims work for all its workers, and completions are written in batches (about 4.5× faster in its own synthetic test). It warns that long transactions are hazardous for queues, and rebuilds bloated indexes with `REINDEX CONCURRENTLY` |
| **Solid Queue** (Rails) | small, separate tables for jobs that are ready, claimed, scheduled, blocked or failed, so the table that workers search stays tiny. Queries are shaped so an index always serves them. Finished jobs are cleared in batches every hour |
| **PGMQ** (Postgres extension) | a time-limited claim (visibility timeout); finished messages move to an archive table; queues can be partitioned and old partitions dropped (pg_partman) |
| **PlanetScale's advice** | keep transactions short; never run long reports on the queue's database; set `idle_in_transaction_session_timeout` and `statement_timeout`; tune autovacuum per table; watch the queue's health before it backs up |

## Message brokers, if Postgres stops being enough

| broker | for us |
|---|---|
| **NATS JetStream** | one small Go program, and one server is enough to start. Work-queue streams with acknowledgement, redelivery and backoff, plus a Python client. A dead-letter path has to be built by us |
| **RabbitMQ** | the most mature job-queue features (acknowledgements, dead-lettering, delivery limits). High availability needs a 3-node cluster since version 4.0, and it is heavier to run |
| **Redis / Valkey streams** | simple, but weaker durability unless configured with care |
| **Kafka** | built for far larger streams than ours |

## What our numbers need

* **At 100,000 uploads a day** there are about three jobs each: extract, process and one more. That is about **3.5 jobs/s on average, perhaps 35 at peaks**. Postgres handles that comfortably if it is built the way Hatchet, River and Solid Queue build it.
* **Notifications to millions of viewers** on the social platform could reach hundreds or thousands a second. That is where a broker earns its place.

## Sources

* Hatchet: [v1 launch thread](https://news.ycombinator.com/item?id=43572733), [architecture](https://docs.hatchet.run/home/architecture)
* [PlanetScale: Keeping a Postgres queue healthy](https://planetscale.com/blog/keeping-a-postgres-queue-healthy)
* [Recall.ai: LISTEN/NOTIFY does not scale](https://recall.ai/blog/postgres-listen-notify-does-not-scale), [DBOS's reply](https://dbos.dev/blog/postgres-listen-notify-scalability)
* [River](https://brandur.org/river), [Solid Queue](https://github.com/rails/solid_queue), [PGMQ](https://github.com/pgmq/pgmq)
* [Synadia: NATS and RabbitMQ compared](https://www.synadia.com/blog/nats-and-rabbitmq-compared) (vendor-written)
