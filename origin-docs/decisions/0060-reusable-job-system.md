# 0060. We build our own job system, reusable in other projects

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner (build our own, reusable), engineering (how) | 2026-12-23 | firm on the aim, likely on the details |

> **Storage refined the same day** by [0061](0061-job-system-storage-and-broker.md): Postgres laid out the way proven queues are, and NATS JetStream for kinds that need high throughput. "Postgres only" below means "Postgres as the source of truth".

**Situation.**

* The owner asked why we build the queue and orchestration ourselves. A ready-made orchestrator (Hatchet) was then considered ([research](../research/orchestrators.md)).
* Engineering's view: e-mail and notifications don't need it, and our own design is sound at our volume.
* The owner's answer: "if we are building our own system, can we build it in a standard way so that, since we are investing in it, we should be able to use it for other projects."

**Decision.**

* We build the job system ourselves, with no Hatchet and no trial of it.
* It is built as a **reusable product**:
  * general concepts (kind, pool, slot, key, fairness key, size, overflow rule, warm hint);
  * rules as settings;
  * standard interfaces (OpenAPI, Idempotency-Key, CloudEvents, W3C Trace Context, OpenTelemetry, Prometheus);
  * Postgres only;
  * a Python worker library and a Modal runner.
* It lives in its own folder, imports nothing from quranp, and has its own versions.
* quranp is its first user, with a configuration of its own.

Details: [job-system](../design/job-system.md).

## Why

* **The investment pays twice.** The part that is hard to get right (claiming, signs of life, timeouts, tries, cancelling, restarts) is written once and can serve every later project.
* **It already knew nothing about our domain** ([0016](0016-knowledge-points-one-way.md)). Making it reusable is mostly a matter of names, settings and packaging, not a new design.
* **Standard interfaces let any language use it** and plug into common tools: generated clients, Grafana, tracing.
* **No new system to run, and no young dependency** holding our job state.
* **Our hardest rules become settings.** Fair turns, CPU→GPU moves, preferring a running container and the move limit are all set per project. Owner question Q3 becomes one setting.

## Other options

* **Hatchet** (or Temporal): much of this comes ready-made, but there is one more system to run, its scheduler is not ours to change, and our moves and reuse rules would still be ours ([research](../research/orchestrators.md)).
* **Our own, made only for quranp:** a little quicker, but the investment serves one project, and domain words creep into the core.
* **A general platform with every feature** (workflows, schedules, multiple projects, a dashboard): the classic trap of building a platform before the product. Features come only when a project needs them.

## What it costs us

* Some extra effort for general names, a configuration file, an OpenAPI description and a worker library: more than a quranp-only service, though not much.
* One more step of translation when reading the docs: quranp says "CPU mode" and "turn key", the job system says "pool" and "fairness key". [job-system](../design/job-system.md) has the table.
* We own the hard code. Its quality rests on our tests: the pretend worker and the kill tests.

## Would change our mind

* The job system taking much longer than planned, or bugs in its failure handling that keep coming back. Then a ready-made orchestrator wins again.
* No second project appearing for a long time. Then the extra generality should stop growing, though what exists costs little.

## See also

* [design/job-system.md](../design/job-system.md)
* [design/jobs-service.md](../design/jobs-service.md)
* [0059. All background work is a job](0059-all-background-work-is-jobs.md)
* [0017. One Postgres database holds the jobs and the queues](0017-postgres-for-jobs-and-queues.md)
