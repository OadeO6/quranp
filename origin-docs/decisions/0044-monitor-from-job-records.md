# 0044. Monitoring reads the job records; charts come from a ready-made tool

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** We already keep every event and time for each job (0025).

**Decision.** Charts are made with Grafana, reading the records of each service through a view meant for that purpose. How and where alerts are sent is decided when we build it, and each channel is a separate small part. One simple check from outside tells us when the system itself is down.

## Why

* No second set of numbers that could disagree.
* Nothing to build for charts.
* Questions about one job and about all jobs are answered from the same data.

## Other options

* **Prometheus with its own metrics:** the usual choice for many servers, but a second system to run. It can be added later beside this.
* **Our own dashboard:** time spent on something that exists.
* **A paid monitoring service:** convenient, but grows with traffic and sends our data elsewhere.

## What it costs us

Heavy charts put load on the job database.

## Would change our mind

Charts slowing down the queue: then they get a copy of the database.

## See also

* [design/monitoring.md](../design/monitoring.md)
* [0025. One list of events per job; each machine times its own steps](0025-events-timed-locally.md)
