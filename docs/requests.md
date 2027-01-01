# The requests service

**Our main backend for now** ([0067](decisions.md#the-three-systems)), and the only door for callers. The front end talks to it directly. It leads each request through its steps ([architecture](architecture.md#from-request-to-result)) and keeps the request's state. Python with FastAPI. Inside it are two modules with their own tables, *files* and *translations*; the business logic (accounts, plans, payments) becomes another module when it is designed, and anything is split into a service of its own only when building the full app shows the need. The exact calls are in [contracts/api](contracts/api.md).

## Who is calling

The API faces the internet, so it needs to know who is calling before accounts exist ([0069](decisions.md#the-three-systems)).

| caller | proves itself with | may |
|---|---|---|
| **a user, through the front end** | a **guest token**: the app asks for a guest identity once, at its first start, and keeps the token | register and upload files, ask for processing, follow, cancel and rerun **their own** requests |
| **an operator** (us: the command-line tool, admin work) | an **operator key** | everything a user may, for any user; the full failed list; rerunning many at once |
| an outside client (later) | a key of its own | as a user, plus webhooks to its server |

* **The guest identity is the turn key.** The backend sets it on every job; a client can't send its own, so nobody gets extra turns by inventing keys ([queues](queues.md#turns)).
* **Tokens are long random strings, stored only as hashes**, not JWTs: looking one up costs one indexed read, and withdrawing one is deleting a row.
* **Accounts come later** and attach to the guest identity, so a person who signs in keeps their requests.
* **Limits against abuse and mistakes:** per guest and per network address, on requests per minute, jobs waiting at once ([20](contracts/settings.md), and never over 100: [0105](decisions.md#the-job-system)) and bytes uploaded a day; new guest identities are limited per address. Floods from one address are stopped first by rules at the Cloudflare proxy; the per-guest counts live in Postgres. No Redis. Checking that a call comes from a genuine copy of the app comes later.

## What a caller says

| | |
|---|---|
| **which file** | **one source file**: our ID for it, given when it was registered and confirmed after upload. A raw video has its audio extracted by us; an audio file is brought to our working form. A request never names a video and lets us choose ([0088](decisions.md#the-three-systems)) |
| **CPU or GPU** | the caller's choice; anyone may choose GPU until plans exist, within a daily GPU spending limit ([queues](queues.md#the-daily-gpu-spending-limit)). The system never switches it |
| **which sources** | translation sources, such as `yusuf_ali`. Without a choice, the default |
| **options** | only `waqf` for now, off by default ([engine](engine.md#settings)) |
| **force** | process again even if a result exists (operator only) |

**We use our own IDs, never names.** Files, videos, audio, requests and results are known by IDs we make. File names, titles and descriptions belong to the client app; we don't need them, don't store them, and build nothing on them.

**Sources, not languages.** A translation is chosen by its source, a named published work, because one language can have several. We use the engine's list as it is, with each source's status and credit line, and its default. A source marked "unavailable" is refused unless the caller explicitly insists.

## While it runs

The front end **asks**: the state, the progress, the time spent so far, the expected time left. Each answer says when to ask next (`poll_after`: about 2 s while processing, longer while waiting in a queue), so a phone never asks more than it needs to. The answer comes from *requests*' own database and costs almost nothing; only the progress mark of a running job is asked of Jobline, once a second for each job at most, however many ask ([0097](decisions.md#the-three-systems)).

* **A phone can't receive webhooks**, so asking is the way for the app.
* **Later:** a push notification when a request is done, as a `push` background job, for when the app is closed; a live stream of progress if asking ever costs too much; webhooks for outside clients with a server, repeated until received ([not-now](not-now.md#later-for-the-backend)).

What a user sees is up to the front end.

Progress is rough but never invented: `waiting, about 2 min` → `processing, 40 %, about 50 s left` → `done`. It comes from the engine's progress marks ([engine](engine.md#progress-marks)). Between marks it moves on with the expected time, but never past the next mark and never backwards. Until enough jobs have run, the expected times are guesses from the engine's own measurements.

A caller can also ask for the **expected wait** before sending anything, for CPU and GPU. The system never refuses a job for being busy: the queue grows, and the caller decides whether to send, choose the other mode, or tell its user to come back later.

## Cancelling

A waiting job is removed. A running one is asked to stop, and does so at its next progress mark; if it hasn't within 30 s, its engine process is ended and restarted, or its Modal call cancelled. Nothing of it is kept. When several requests share the job, it goes on until the last one is cancelled.

## Failed requests and reruns

A request that ends without a result is **failed**, with a reason ([contracts/api](contracts/api.md#why-a-request-fails)). Nothing that failed is thrown away.

* Failed requests are kept in **one list**, with their reason, mode and time, and can be filtered by them.
* **A user** sees their own failed requests and can rerun one.
* **An operator** sees everyone's, and can rerun one, all, or those matching a filter, for example every `gpu_unavailable` from last night.
* **A rerun is a new request that names the failed one** ([0096](decisions.md#the-three-systems)), so the failed one keeps its reason and its record. It uses the same file, sources and options, and the same mode unless the call names another. As a new holder it asks for its job again ([0091](decisions.md#the-job-system)), so the tries start again. Who reran it and when is recorded, and a request can be rerun only once: after that, the new one counts.
* There are **no automatic reruns** for now.

## The files module

All files live in object storage. *Files* knows where they are, what they contain and which belong together.

| file of one video | made by | used for processing? |
|---|---|---|
| **raw video** | the client | yes, if there is no separate audio |
| **audio** | the client, separated from the video | yes, preferred: much smaller to fetch |
| **video without sound** | the client, if it can | no; only stored |
| **working audio** | us, the first time a file is used | the 16 kHz mono sound the engine hears |

### Uploads

A file reaches storage in one of two ways ([0068](decisions.md#the-three-systems)). Either way it ends at the place we chose, `videos/{video}/{file}`, and counts only once it is **confirmed**.

**1. Straight to object storage: the main path.**

1. The front end registers the file: its kind, the video it belongs to, its size and type. *Files* answers with our file ID and a signed **upload link** for that one place.
   * Up to 100 MB: one link for the whole file.
   * Larger: a multipart upload, with one link per part. A part that fails on a weak mobile connection is sent again on its own, without starting over.
2. The front end uploads the file to object storage with those links. It never passes through our server.
3. The front end **confirms** it. *Files* finishes the multipart upload if there was one, checks that the object is there with the declared size, and marks the file `uploaded`.

**2. Through the API.** The client sends the file's content to *requests*, which streams it to storage without holding it in memory, up to 100 MB. It suits small audio files, the command-line tool and outside clients with a server. The file is `uploaded` when the call returns.

* **The client never chooses where it writes.** A link is for one place, expires after 24 hours, and is signed with the declared size and type: storage refuses a bigger body or another type (checked on R2, [note](notes/2026-12-24-storage-compatibility.md)). The client sends exactly the `Content-Type` and `Content-Length` the answer names. The size is checked once more at confirmation.
* **Asking for processing needs an `uploaded` file**; otherwise the call is refused at once, and no request is made.
* **A file registered but never confirmed** stays `registered`. Its link expires. The parts of an upload that was never finished lie in storage without being a file; R2 deletes them after a week by its own rule, which we keep. Like everything else it isn't deleted automatically; such files are listed for a person to look at.
* **Files already in our storage**, such as our own test sets, are registered by an operator by their place.
* This follows "the file first, then the pointer" ([consistency](consistency.md)): the object is written before *files* records it as uploaded.

**Nothing is deleted automatically.** Files stay until someone explicitly asks for their removal, so old recordings can be processed again with a better engine. Deleting on request is not designed yet ([not-now](not-now.md#deleting-a-users-data)).

**Why keep a working audio** instead of extracting it each time: every machine then hears exactly the same sound (another version of the extraction tool can decode slightly differently and change close decisions in the engine); its length and identity are needed before queueing anyway; and a small file travels to Modal instead of a whole video.

### Extraction and identity

The first time a file is used, an `extract` background job ([queues](queues.md#kinds-of-job)):

1. fetches the file the request names, and checks by its tag that the content is still the one that was confirmed: the upload link works for a while longer, and something else may have been sent since (`file_changed`, [0086](decisions.md#the-three-systems));
2. checks that it can be read and is within the length limit (60 min to start). A bad file is refused here, before it costs anything, with `not_audio` or `too_long`;
3. extracts the audio in the engine's one form, 16 kHz mono, with the engine's own `quran_engine.audio` code, in a process of its own, shut in and with limits ([0094](decisions.md#the-three-systems));
4. stores it as the working audio, under its audio hash. The original file stays where it is;
5. returns two identities, which *files* records:

| identity | what it is | what it catches |
|---|---|---|
| **file hash** | hash of the file as received, made by the extract worker, the first to read the whole file ([0090](decisions.md#the-three-systems)) | exactly the same file again, for the records |
| **audio hash** | hash of the extracted audio, with the extractor version | the same sound in another file, such as a video and the audio copied out of it into `.m4a` (F29). Results are stored under it |

Doing this first means paid GPU time is never spent decoding video, and the length is known before placing, so waits can be estimated and a long recording isn't sent to a machine without enough memory. Another extractor version may decode slightly differently: that can cause a repeat, never a wrong match.

### How the client separates the audio matters

Measured on 34 real videos (F29):

| how the audio was separated | same sound as our own extraction? | same timing? |
|---|---|---|
| copied as it is into an **`.m4a`** file | yes, bit for bit, in all 34 | yes |
| copied into a bare **`.aac`** file | in 16 of 34 | **no: 18 of 34 were 46–161 ms late** |
| re-encoded into an `.m4a` | no | yes |

Copying into `.m4a` is the right way, and the fastest. A bare `.aac` loses where the sound starts, so every caption would be late, and nothing in the file lets us correct it. Re-encoding works but counts as different audio, so the same recording sent once as video and once re-encoded would be processed twice. This must be part of what we tell client developers.

### Places in storage

```
videos/{video ID}/{file ID}
working-audio/{audio hash}.flac
processed/{job ID}/{attempt}
```

The attempt is part of a result's place, so two machines working on the same job can never overwrite each other. The database says which one counts.

## Reuse: never processing twice

A processing job's **key** is the audio hash, the options that change processing (`waqf`) and the lowest engine version still accepted. The same key is the same job, waiting, running or finished long ago, on CPU or GPU ([contracts/data](contracts/data.md#the-key-that-prevents-double-work)). So:

* **A stored result is reused whichever mode made it.** CPU and GPU results had the same words on 710 of 729 recordings and were equally accurate (F13).
* **It is reused across users.** A result holds no personal data.
* **It must come from an engine version we still accept.** Raising that minimum is how a serious fix reaches old results ([engine](engine.md#versions)).
* **`force`** makes a new job on purpose; the older result is kept.
* **Same audio, twice at once:** the second request joins the running job, as above.
* **Another source** never needs the audio again.

**A job whose result nobody can use** is put on a list: its answer makes no sense, its place holds nothing or something we can't read, its captions show words that don't exist, or a worker that wasn't updated made it with a version we no longer accept. Its requests fail (one that was `done` already answers `409 result_lost`), and whoever asks next, or reruns, gets a new job with a key of its own ([0099](decisions.md#the-three-systems)). Otherwise the same key would bring back the same broken result for ever.

A re-encoded or trimmed copy has another audio hash and is processed as new. That costs money but is always correct.

## The translations module

It makes the text of a source for a processing result with the engine's light `engine.translate` package, which needs no speech models (F26). It runs inside the request, in milliseconds once a source is loaded, and is not a job. A translation is stored once per processing result, source and translation version, as a row in Postgres ([0095](decisions.md#the-three-systems)), and can always be made again.

* It keeps the list of sources with their language, status and credit line.
* A translation can't be made: it is tried again by itself; the processing result is safe.
* Memory: three sources loaded took 0.9 GB (F26). Offering all of them needs several GB, or loading on first use (M3).
* Only 2 of the 16 sources are cleared for commercial use, both English (F28). Their licences must be checked again before charging money ([not-now](not-now.md#permission-for-translations)).

## The result

The caller gets our own result format with its own version, built from what the engine returns, so the engine can change without breaking an app in use ([contracts/result](contracts/result.md)). It holds the captions with times, Arabic, verse numbers and word times, the text of each source asked for, a mark where the engine is unsure, and whether a person should check it. **"No recitation found" is a normal result**, not a failure. Every result leads back to the exact engine build that made it.

Each request stays on record with its choices, events, times and result, and Jobline's record of its job names the worker, for monitoring, comparing engine versions and answering "what happened to my video?".

## Catching up

Events and repeated deliveries are the normal way *requests* hears of a job. A small loop checks behind them every minute, in case something was missed:

* a request waiting on a job for much longer than expected asks Jobline for the job's state, and catches up if it changed. If Jobline doesn't know the job, or doesn't know that this request needs it, for example after it was restored from an older backup, it is asked for once more;
* (later) files still `registered` a day after their link was made are listed for a person;
* outbox rows that keep failing to deliver are counted and alerted on.

It calls the same services as the API ([repository](repository.md#backend-the-main-backend)), so it can't take a path the API wouldn't.

## How it is built: the backend's stack

| layer | choice | why |
|---|---|---|
| language | **Python 3.12** | the engine's tested version; *files* and *translations* run the engine's own code |
| web framework | **FastAPI** on Uvicorn, async | a small API; it produces an exact OpenAPI by itself ([contracts](repository.md#contracts-how-a-change-stays-in-step)); async suits many phones asking at once and long uploads streamed through |
| models and validation | **Pydantic 2** | request and response models in `api/`; job inputs and results from the generated `quranp-contracts` |
| settings | pydantic-settings | values from `config/backend.yaml`, secrets from the environment only |
| database | **PostgreSQL**, database `quranp`, a schema per module; **SQLAlchemy 2** (async) with **psycopg 3**; **Alembic** migrations | one transaction across modules; the Jobline client library works inside the same transaction |
| jobs | **Jobline client library** | transactional enqueue into `job_outbox`; Jobline's signed CloudEvents arrive on an internal port ([0084](decisions.md#the-three-systems)) and are stored once by event ID |
| storage | **boto3** against the S3 API | signed links (single and multipart), HEAD at confirmation, uploads through the API streamed in parts, never held in memory. R2 or SeaweedFS by five settings ([check](notes/2026-12-24-storage-compatibility.md)) |
| who is calling | opaque tokens and operator keys, stored as hashes | above, [who is calling](#who-is-calling) |
| limits | counters in Postgres; flood rules at the Cloudflare proxy | no Redis to run |
| translations | `quran_engine.translate`, in process | milliseconds, no speech models |
| extract worker | Python on `jobline-worker`, `quran_engine.audio`, **ffmpeg pinned to one version** | the extractor version is part of the audio hash |
| observability | OpenTelemetry for FastAPI, SQLAlchemy and httpx; Prometheus `/metrics` on the internal port; JSON logs with the trace ID | [monitoring](operations.md#monitoring) |
| tests | pytest; FastAPI's test client; testcontainers for Postgres and SeaweedFS; contract tests on `contracts/examples` | the checks in the [work plan](work-plan.md#requests-service) |
| packaging and running | a uv workspace member; a Docker image on `python:3.12-slim`; behind the Cloudflare proxy | [repository](repository.md), [operations](operations.md) |

## Trying it without any app

```
quranp process recitation.mp4 --mode gpu --source yusuf_ali -o captions.json
```

The command-line tool uses the same API, with a guest token or an operator key: it registers and uploads a file, shows the progress and saves the result. With it the whole path can be used and tested before the app exists. Interrupting `process` stops the request. `result` waits for one that was made before, `rerun` runs a failed one again, and `cancel`, `sources` and `failed` do what they say; `failed` lists your own, or everybody's for an operator, who also has `rerun-failed`.
