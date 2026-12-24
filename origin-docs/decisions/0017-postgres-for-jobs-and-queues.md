# 0017. One Postgres database holds the jobs and the queues

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | likely |

> **Refined on 2026-12-23** by [0060](0060-reusable-job-system.md), our own reusable job system, and [0061](0061-job-system-storage-and-broker.md): Postgres laid out the way proven queues are, with a broker only for kinds that become very frequent. The comparison below missed Postgres-based orchestrators ([research](../research/orchestrators.md)).

**Situation.** Jobs take seconds to minutes. Even 100,000 a day is about one a second.

**Decision.** Jobs, events, workers and both queues live in one Postgres database, which belongs to the *jobs* service. The other services have databases of their own ([0048](0048-four-services.md)); at first all of them are on the same database server.

## Why

* A job's state and its place in the queue change together, so they can't disagree.
* Taking turns and "how long is the wait?" are ordinary queries.
* One system to run and back up.

## Other options

* **Redis with a job library:** fast, but jobs then live in two places, and our ordering rules don't fit its simple queues.
* **A cloud queue service:** little to run, but no control over order.
* **A workflow engine such as Temporal:** strong on retries, but a lot to learn and run for a job with one main step.
* **Kafka:** made for far larger streams.

## What it costs us

We write the queue logic ourselves. The database is a single point of failure.

## Would change our mind

Hundreds of jobs a second, or many jobs made of several dependent steps.

## See also

* [design/queues.md](../design/queues.md)
