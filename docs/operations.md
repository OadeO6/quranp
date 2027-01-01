# Operations

## Where it runs

```
 one small server, always on                     elsewhere
 ├─ requests        the door, with files         ├─ database server, managed for us
 │                  and translations inside      ├─ object storage
 ├─ job system      queues, placer, records      ├─ CPU nodes (the processor's CPU agents)
 ├─ one GPU worker per Modal account (processor)  └─ Modal accounts (our Modal function)
 └─ background workers  extraction, later e-mail …
```

* **Each program is a container of its own**, and all start with one command. They share a small server at first; because they only talk over the network, any of them can move to its own server later without a change in code.
* **Nothing else runs on a CPU node.** The engine uses a node's CPU completely, and anything beside it would slow down exactly when we are busy.
* **A managed database server**, with one database per system: one for *requests* (a schema for each module) and one for the job system, which runs nothing else. It holds every job and request record, so good backups are worth paying for.
* **Object storage that doesn't charge for downloads**, since workers fetch from it all day. Cloudflare R2 fits (F27); anything compatible with S3 can replace it.
* **A public address** for *requests*, which the front end calls straight from people's phones, behind a proxy that ends HTTPS and absorbs floods (Cloudflare fits, since storage is there already). The CPU nodes elsewhere reach Jobline's worker side over a private network (Tailscale), so nothing but the API faces the internet ([0072](decisions.md#the-processor)).
* **Memory:** *translations* used 0.9 GB with three sources loaded (F26).

**Looking after it**

* **Backups:** the database provider makes them daily and can go back to any moment of the last days. A restore is tried before launch, not for the first time on a bad day. If the database were lost anyway, the results are still in object storage; the history of requests would be gone.
* **Updating a program:** the new one starts, the old one finishes its calls and stops. Contracts only gain fields, so programs can be updated one at a time ([contracts/job-system-api](contracts/job-system-api.md#changing-a-contract)).
* **Changing a database** is part of its program's update, done so that the previous version still works with it.
* **One of each program, one database server,** is accepted for the first launch, because jobs survive a restart. It is looked at again before any social platform.

## Access and secrets

This is about programs, not people. Accounts and sign-in belong to the business logic.

| who | proves itself with | may |
|---|---|---|
| a **user**, through the front end | a guest token, one per app install | use *requests* for their own files and requests only |
| an **operator** (the command-line tool, admin work) | an operator key | use *requests* for anyone, and the operator calls |
| a **CPU agent**, **GPU worker** or **background worker** | its own key | use the workers' side of the job system |
| *requests* | its own key | use the clients' side of the job system |
| a **Modal container** | nothing: it never contacts our services | – |
| a **processor worker**, for storage | a storage key limited to reading working audio and writing results | – |

* **One key each.** Losing one means withdrawing that one, and nobody else notices. Keys are stored as hashes on our side.
* **Files are never public.** Whoever needs one gets a link to that single file, which stops working after an hour. A GPU worker makes such a link for each Modal call when the call starts, not when the job is queued.
* **Upload links** let a front end write one file, at the place we chose, up to its declared size, for 24 hours ([requests](requests.md#uploads)). Storage itself holds no key that a phone could misuse.
* **A Modal account's token** exists only in that account's GPU worker. The job system never sees it.
* **Secrets are not in the repository** and not in a container image. They are given to a program when it starts.
* **Workers learn nothing about people.** They get a job number, the options and the places of the audio and the result.
* **Limits against abuse and mistakes:** per guest and per network address, on requests per minute, jobs waiting at once and bytes uploaded a day; new guest identities per address. Generous enough that normal use never reaches them. They protect the system; they are not business limits.

## Updating

* **A new extractor version** (another ffmpeg, or a change in `quran_engine.audio` that alters samples). Each version has a queue of its own, `extract-1`, `extract-2` and so on, so no worker is given a job of the other version ([0100](decisions.md#the-three-systems)):
    1. Add the new queue to `config/jobline.yaml`, beside the old one, and restart Jobline.
    2. Start the new extract worker beside the old one.
    3. Update the backend. From then on it asks for the new version.
    4. When no job of the old queue is left (waiting, with a worker, or between two tries), stop the old worker and take its queue out of the configuration. A job left in a queue that isn't configured any more waits for ever, and nobody is told.

## Monitoring

Progress is about one job ([requests](requests.md#while-it-runs)). Monitoring is about all of them: is the system healthy, where does time go, and what needs a person?

**Four views**

1. **Right now:** the CPU and GPU queues (how many wait, the oldest, the expected wait); the background queues (how many wait, the oldest, how many failed their last try); running jobs (which machine, which step, how far, how long); CPU nodes (alive or silent, places used, free memory, build); GPU accounts (running containers, places used, healthy or paused).
2. **One request, from start to finish:** every event with its time, every attempt with its machine, where the time went, and the error if there was one. This answers "what happened to my video?".
3. **Over time:** waiting, starting and running times (the usual case and the slowest 5 %); audio processed per machine; cold starts and their length; GPU spending per day against its limit; failures by reason; retries; moved jobs; requests answered from an earlier result.
4. **Quality of the results, for each engine build:** the share marked "a person should check this", with unsure captions, or with no recitation found. A bad release causes no errors; it shows up here first.

**Where the numbers come from:** the job records and events we already keep. Grafana draws the charts, reading each system through a view offered for that, so there is no second system that could tell a different story. Machines add a little with each sign of life: free memory, places used, and the CPU time taken away by the cloud host (which has already distorted measurements on our current server). The time record of each request is in [contracts/events](contracts/events.md#the-time-record).

**Logs** are for details. Every line carries the request's trace ID (W3C Trace Context), so all lines about it can be found together, whichever program wrote them. When an engine process crashes or hangs, its last state is stored with the attempt.

**Alerts.** How and where they are sent is decided when we build it; each channel is a small separate part. Few enough that each is taken seriously:

| alert | means |
|---|---|
| oldest waiting job over the limit (CPU 15 min, GPU 2 min) | too little capacity, or nothing is being handed out |
| no CPU node alive, or no GPU account usable | a mode is down; its requests are failing |
| a node went silent, or an account was paused | capacity lost |
| the day's GPU spending limit is used up, or 80 % of it before noon UTC | GPU closed for the day, or about to be |
| a job got stuck twice, failed with an internal error, or a background job used its last try | something worth looking at |
| failures well above normal | something has just broken |
| a request that nothing has happened to for an hour, though its job is over | its result can't be fetched or its texts can't be made. While something is away we try without end, so this never fails by itself |
| the queue database shows strain (dead rows, an old open transaction, slow claims) | the job system is falling behind |
| one of our programs isn't running | nothing else on this list can be trusted |

The last one can't be checked from inside: a simple outside service calls a health address every minute and raises the alarm when the answer is missing or late.

## When things fail

| what happens | what we do |
|---|---|
| the file is not usable audio, or too long | refused before the queue, with a clear reason; no retry |
| the engine runs out of memory | try once more on a machine with more memory |
| a machine disappears, or Modal interrupts a container | the job starts again from the beginning on another worker |
| a job is stuck | record where it hangs, stop it, try once more elsewhere |
| the engine has an internal error | try once more elsewhere; a second time, fail and alert |
| a node keeps failing | stop sending it work; alert |
| a Modal account runs out of credit, is blocked, or has a broken deploy | stop using it for a while; the other accounts go on; alert |
| the day's GPU spending limit is used up | new and waiting GPU requests fail with `gpu_daily_limit`; running ones finish; moves stop; alert ([queues](queues.md#the-daily-gpu-spending-limit)) |
| no worker of a mode is usable for longer than the grace period | new and waiting requests of that mode fail with `gpu_unavailable` or `cpu_unavailable`; running ones carry on ([queues](queues.md#if-no-worker-of-a-mode-can-work)) |
| any failure | the request is kept in the failed list and can be rerun ([requests](requests.md#failed-requests-and-reruns)) |
| the job system is down | running jobs finish and store their results; nothing new starts; workers report when it is back |
| *requests* is down | the app can't reach us, though uploads straight to storage still work; running jobs don't notice; events to *requests* are repeated until it is back |
| a job's event never reaches *requests* | the catching-up loop asks Jobline about requests waiting longer than expected ([requests](requests.md#catching-up)) |
| an upload is never confirmed | the file stays `registered`; its link expires; it is listed for a person to look at |
| a translation can't be made | tried again by itself; the processing result is safe |
| object storage is down | workers wait it out for some minutes, and each job is tried again. After about seven minutes an extraction gives up and its request fails with `storage_unavailable`; rerun those when storage is back. Uploads fail meanwhile anyway |
| object storage refuses a worker (a wrong or withdrawn key) | the worker ends itself and hands its jobs back instead of failing one after the other: at once if it has stored nothing yet, and otherwise with the third job in a row ([0124](decisions.md#the-processor)). Its jobs wait for one that storage accepts; the platform starts it again and again, and its log says why |
| a worker is slow, not dead, and its job runs twice | the first result counts; the other is ignored. Processing changes nothing but its own result |

## Testing

Two different questions, tested in different ways.

**Are the captions right?** The engine's existing method moves with it: old and new versions run over the same recordings, and every difference is read ([engine](engine.md#how-the-engine-moves)).

**Does the system hold together?** A **pretend worker** speaks the real worker protocol but returns a prepared result after a few seconds. It can be told to be slow, fall silent, crash, report twice, or send nonsense. Nearly everything can be tested with it, quickly and without cost.

| test | what it proves |
|---|---|
| **contracts** | both sides of every call understand the same example messages, in Go and in Python |
| **the whole path** | a file goes in, the right result comes out, for video and for audio |
| **the rules of the queue** | turns, the 20-minute move limit, failing clearly when a mode can't work, reruns. With a simulated clock, an hour passes in a moment |
| **killing things** | each program and the worker is stopped at every point of a request. The request must still finish, exactly once |
| **the same request twice** | also at the same instant: one job, two answers |
| **many at once** | thousands of waiting jobs: the queue stays fast and fair. With it, load test M7 |

**Killing things is the most important one.** We promise that no crash loses a job; that is only worth something if we break it on purpose regularly.

**And for real:** a pretend worker proves the plumbing and nothing more. After every deployment, one short recording is processed on a CPU node and on every Modal account and compared with the known result, about a cent per account. Every time the engine's history skipped this, the owner found the fault by hand.
