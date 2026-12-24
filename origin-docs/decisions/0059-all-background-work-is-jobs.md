# 0059. All background work is a job; processing is its special kind

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner (the idea), engineering (how it works) | 2026-12-23 | firm on the idea, likely on the details |

**Situation.** The design had only one kind of job: processing, on CPU or GPU. Extracting the audio ran as "background processes beside the door", and later work such as telling a caller, sending e-mail or push notifications had no home. The owner pointed out that processing is only the most demanding of many kinds of background work: "there are other background jobs too, like the extraction, email sending in the future, notification etc."

**Decision.** Every piece of background work is a **job** with a **kind**. The *jobs* service keeps all of them, with the same states, attempts, events and times. Kinds come in two families:

* **Processing** (kind `process`, in mode CPU or GPU). Unchanged: the one placer hands these to places on CPU servers and Modal accounts, with turns, moves, progress marks and stuck detection.
* **Background jobs.** The first is `extract`; later ones will include telling a caller, e-mail and push notifications. **Background workers** on our side run them. Each kind has its own queue, so a short job never waits behind processing. A free background worker takes the oldest due job of the kinds it serves directly, without going through the placer.

Each kind declares its family, which workers serve it, how many may run at once, its time limit, how many tries it gets with what wait between them, and whether it reports progress. **Adding a kind** means declaring it and running a worker that serves it.

## Why

* **One picture of all background work.** Every job's states, times and failures are in the same records and the same monitoring views. "What happened to my video?" shows extraction, waiting, processing and notifying in one list.
* **Tries, time limits, records and alerts are written once**, not again for every kind.
* **Extraction keeps what mattered about doing it before the queue.** It has a queue of its own, so it never waits behind a minute-long processing job or runs on a paid GPU. It finishes before the processing job is created, so "never process twice" ([0009](0009-never-process-twice.md)) still decides on the audio hash before any engine starts.
* **The same key rule applies.** An `extract` job's key is the file hash plus the extractor version, so the same file is never extracted twice.
* **Background jobs don't pass through the placer.** Many small jobs later, such as notifications on the social platform, can't slow down the handing out of processing ([0055](0055-one-placer.md)).
* **The *jobs* service still knows nothing about the Quran, files or callers** ([0016](0016-knowledge-points-one-way.md)). It treats a job's input as opaque.

## Other options

* **Extraction as background processes beside the door** (the earlier design): no tries, records or monitoring, and every later kind would need the same again.
* **A ready-made task queue inside each service** (Celery, Procrastinate, River, …): tries come for free, but there would be two mechanisms for background work, two places to look when something is slow, and a library tied to each service's language.
* **A workflow engine** (Temporal, Hatchet, Inngest): strongest for schedules and chains of steps, but a large system to run and learn, for jobs that are one step each.
* **A managed cloud queue** (AWS SQS, Google Cloud Tasks, Cloudflare Queues): nothing to run, but the job records would live with another vendor, apart from processing.
* **Background jobs through the placer:** they need no fair turns or placement. It would only make the placer a bottleneck.
* **Extraction as the first step of processing, on the CPU or GPU workers:** the audio hash would be known only after a worker had started, so a repeat would be found too late, and paid GPU time would decode video.

## What it costs us

* The *jobs* service becomes the backbone of all background work: while it is down, nothing in the background is handed out.
* We write the background queue ourselves: a table, a claim that only one worker can win, and the time of the next try. It is small, but ours to get right.

## Would change our mind

Background jobs growing to a volume or variety (schedules, chains of jobs, rate limits for outside services) that a ready-made queue handles better than our small one.

## See also

* [design/jobs-service.md](../design/jobs-service.md#kinds-of-job)
* [design/intake-and-reuse.md](../design/intake-and-reuse.md)
* [specs/worker-protocol.md](../specs/worker-protocol.md)
* [0023. Recognise audio by two hashes](0023-two-hashes.md)
* [0055. One placer hands out all jobs, one after another](0055-one-placer.md)
