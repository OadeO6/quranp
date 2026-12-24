# Ready-made orchestrators against our rules

*Research, 2026-12-23. Checked against the vendors' current documentation on that day. Prompted by the owner's question: "is there a reason why we are building everything ourselves and not using an existing technology?"*

## Why this was needed

The jobs service was designed to be written by us ([0017](../decisions/0017-postgres-for-jobs-and-queues.md), [0059](../decisions/0059-all-background-work-is-jobs.md)). The tools it was compared with were Redis queue libraries, Temporal "as a lot to learn and run", and Kafka. Two things were missing from that comparison:

* **Postgres-based orchestrators** such as Hatchet, which now have fair turns, priorities and worker routing built in;
* **Temporal's priority and fairness**, generally available since May 2026.

## What a ready-made orchestrator would give us

The generic machinery: claiming work, leases, signs of life, timeouts, tries with waits, cancelling, recovering after a restart, schedules, rate limits, multi-step flows, and a dashboard of every run. This is most of the code the jobs service would need, and the part where home-made queues usually go wrong.

## Our rules, one by one

| our rule | Hatchet | Temporal |
|---|---|---|
| CPU and GPU queues, places per worker | separate tasks, or worker labels; worker slots | a task queue per mode; a worker's concurrent activities |
| lanes: people waiting before background work | priority 1–3, but only among runs of the same workflow | priority keys, GA May 2026 |
| fair turns between users | concurrency key with `GROUP_ROUND_ROBIN` | fairness keys with weights, GA May 2026 |
| a running Modal container first | worker labels can change while the worker runs (`upsert_labels`), and labels can be preferred with weights instead of required | no direct equivalent; a task queue per account and our own choice |
| progress marks; stuck after 2 min without one | execution timeout, extended with `refresh_timeout` at each mark | activity heartbeats carry the progress; a heartbeat timeout marks it stuck |
| same key = same job, join a running one, reuse a finished one | idempotency keys **reject** a duplicate and point to the existing run; a finished run is not reused. Reuse stays ours | a workflow ID per key can make the second start attach to the running one; reuse of finished results stays ours |
| CPU→GPU moves: only when the GPU side is idle, at most 20 min of audio an hour | not built in: a small mover of ours | not built in: a small mover of ours |
| Modal only processes; credit safety | unchanged: the GPU worker is a Hatchet worker on our side that makes one Modal call per job | unchanged, the same way |
| a request's steps: extract, process, translate, tell the caller | a workflow of tasks | a workflow |
| schedules, rate limits | built in | built in |
| what it takes to run | MIT licence. Runs on Postgres alone; RabbitMQ is optional. The single `hatchet-lite` image is meant for development and low volume, so production runs its engine properly. A cloud version exists | MIT licence. A server cluster with its own database, or Temporal Cloud (paid). Workflow code must follow strict determinism rules |

## Reading

* **The reasons for building our own were sound against simple queues, but not against these two.** Both cover our fairness, lanes, routing, timeouts and cancelling. Only the CPU→GPU mover and the reuse of finished results stay ours in either case.
* **Hatchet fits our shape more closely:**
  * it runs on Postgres, which we already have;
  * round-robin turns, priorities and changeable, weighted worker labels map almost one to one onto turns, lanes and "running container first";
  * it is lighter to run than Temporal.
* **Hatchet's risks:**
  * a young company (seed stage), though fully MIT;
  * priority only orders runs of one workflow;
  * how its scheduler behaves under our rules has to be tried, not read.
* **Temporal is the most proven, and the heaviest.** Its determinism rules and its server are a real cost for a small team.

## Sources

* Hatchet: [concurrency](https://docs.hatchet.run/home/concurrency), [worker affinity](https://docs.hatchet.run/v1/advanced-assignment/worker-affinity), [timeouts](https://docs.hatchet.run/v1/timeouts), [priority](https://docs.hatchet.run/v1/priority), [idempotency](https://docs.hatchet.run/v1/idempotency), [Hatchet Lite](https://docs.hatchet.run/self-hosting/hatchet-lite), [licence](https://hatchet.run/blog/two-years-open-source)
* Temporal: [priority and fairness](https://docs.temporal.io/develop/task-queue-priority-fairness), [GA announcement](https://temporal.io/blog/task-queue-priority-and-fairness-your-task-queue-your-way)
