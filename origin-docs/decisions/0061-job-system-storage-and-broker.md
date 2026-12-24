# 0061. The job system keeps Postgres as its source of truth, built the proven way, with a broker only where a kind needs it

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner (the concern and the direction), engineering (how) | 2026-12-23 | likely |

**Situation.** The owner warned that plain Postgres has limits as a queue, and that future traffic may be high. They suggested mixing in a background queue, a lightweight one for ordinary jobs, and building on something established. Hatchet and other systems were studied to see how they deal with those limits ([research](../research/postgres-queues.md)).

**Decision.**

* **Postgres stays the source of truth for jobs**, laid out the way established systems do it ([job-system](../design/job-system.md#how-it-is-built-the-way-established-systems-do-it)):
  * small tables for waiting and running jobs, with history kept apart;
  * history in partitions by time, archived whole;
  * nothing else running on the queue's database, and short transactions;
  * workers never connect to the database;
  * writes and claims in batches;
  * no `LISTEN/NOTIFY`;
  * growing numbers as row IDs;
  * the queue's health measured and alerted.
* **Each kind has a transport.** `postgres` is the default. With `broker`, waiting jobs live in **NATS JetStream**, and Postgres keeps only failures and counts.
* **No broker runs until a kind needs it:** more than about 100 jobs a second, or signs of strain on the queue database. Workers' code doesn't change when a kind switches.

## Why

* **Hatchet works this way.** It stayed on Postgres after considering ClickHouse and Kafka. It fixed the failures of its naive first version with these same measures, and treats a broker as optional "for higher throughput deployments". River, Solid Queue and PGMQ use the same measures.
* **Our numbers fit Postgres with room to spare.** At 100,000 uploads a day there are about 3.5 jobs/s on average and perhaps 35 at peaks. Hatchet's Postgres-only setup handles "hundreds of tasks/sec per engine instance".
* **Very frequent small jobs are a different matter.** Notifications to many viewers would make one Postgres row per job wasteful. A broker is made for that, and the transport setting lets those kinds use one without touching the rest.
* **A broker before it is needed would be one more system to run, and two places for the same job** (the database and the broker), which need care to keep in step.
* **NATS JetStream** is established and light: one small Go program, one server enough to start, work queues with acknowledgement and redelivery, and a Python client.

## Other options

* **A broker for all ordinary jobs from the start:** more to run now, with no load that needs it, and every job in two places.
* **RabbitMQ as the broker:** richer job features (dead-lettering, delivery limits), but high availability needs a three-node cluster and it is heavier to run. It stays the alternative if JetStream's gaps hurt.
* **Redis or Valkey streams:** simple, but weaker durability unless configured carefully.
* **Kafka:** built for far larger streams.
* **River as the Postgres layer inside our server:** proven code, but its workers must be Go functions inside the same program. Ours are separate Python processes, so we would be working against its design.
* **Plain Postgres with simple polling and `LISTEN/NOTIFY`** (the earlier sketch): exactly the design that failed for Hatchet at scale.

## What it costs us

* More care in the database layout from the first version: partitions, separate tables for waiting and finished jobs, batching.
* Two transports to support once a broker is switched on.
* A broker kind keeps less detail per job: failures and counts, not every job's times.

## Would change our mind

* The queue database straining well below the expected numbers.
* A need for a broker's features (fan-out to many consumers, replay) even at low volume.

## See also

* [research/postgres-queues.md](../research/postgres-queues.md)
* [design/job-system.md](../design/job-system.md)
* [0060. We build our own job system, reusable in other projects](0060-reusable-job-system.md)
* [0017. One Postgres database holds the jobs and the queues](0017-postgres-for-jobs-and-queues.md)
