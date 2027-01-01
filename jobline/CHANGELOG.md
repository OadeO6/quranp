# Changes

## 0.1.0 (not released)

* The contracts of the clients' side, the workers' side and the configuration.
* The server: jobs with keys and holders, direct and placed pools, attempts that belong to one worker until they are over, retries and time limits, reruns, signed events, one active copy with spares, health, metrics and traces.
* A pool can say how long it may go without a usable worker (`unavailable_after`). After that, whoever asked for it is told that their job failed with `pool_unavailable`; a job that others want elsewhere goes on for them. A waiting job waits where somebody who still needs it asked for it; while that is so, it only moves to a pool with a worker that takes a job of its size. The same holds when it comes back from a worker. In a direct pool every worker takes any size.
* Handing out and settling jobs costs the same however many wait and however many people hold one (only moving a job to another pool costs a row for each holder), also for a worker that refuses large jobs. When very many have to be told something, hundreds are settled in one transaction, and their events are read from the outbox and taken off it many at a time. A silent worker is noticed whatever else goes on, over 3 more database connections for each server. `jobline migrate` can run beside the version before: it holds no lock for longer than a moment however many jobs wait, tries again when that version is in its way, and begins again where it was cut off.
* The active copy keeps its lock while the database is only slow: it gives up after 10 s without an answer, not after 2.
* What a connection that died without a word had locked is free again after 10 s, also if Postgres was sending an answer. The server needs Postgres to run on a system that knows `tcp_user_timeout`, such as Linux; elsewhere that setting is ignored.
* Letting go of a job by its kind, key and holder (`POST /v1/release`), and through the outbox, in the project's own transaction. The outbox table has two more columns (`OUTBOX_CHANGES`).
* The Python libraries: asking for a job inside one's own transaction, the relay, checking events, a worker that is one function, may prepare itself before its first job and can hand a job back when it can't work (`HandBackError`), and a pretend worker for tests.
