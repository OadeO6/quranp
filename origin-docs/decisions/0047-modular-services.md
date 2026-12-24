# 0047. Modular services, each in the language that suits it

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** Decision 0041 made the processing system one Python program with three processes.

**Decision.** The system is built from separate services with clear jobs. They needn't all be written in Python.

## Why

* Each part can be changed, replaced or scaled alone.
* The right tool can be used for each job.
* More accounts, servers, sources and alert channels can be plugged in.

## Other options

* **One program (0041):** less to run, but everything is tied to one language and one release.
* **Python everywhere (0027):** simple, but an unnecessary rule.

## What it costs us

More things to run, and calls between services that can fail. How we limit that is in the services page.

## Would change our mind

Spending more time on the connections between services than on the services.

## See also

* [design/services.md](../design/services.md)
* [0048. Four services: requests, files, jobs, translations](0048-four-services.md)
