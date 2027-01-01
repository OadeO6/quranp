# Glossary

One word for each idea. Where other words are common, the row says which to avoid.

## The three systems

| word | meaning |
|---|---|
| **quranp services** | our main backend for now: the door for callers and the flow of each request. Today one service, *requests*, holding the *files* and *translations* modules ([architecture](architecture.md)) |
| **job system** | our own system for all background work, reusable in other projects; working name **Jobline** ([job-system](job-system.md)). *Avoid:* jobs service, queue service |
| **processor** | the system that runs the engine: the engine, the CPU agent on each node, and the GPU worker with our Modal function. It takes processing jobs from the job system and knows nothing about requests or callers. *Avoid:* worker node, engine service |
| **service** | a separate program with its own data, reached over the network. *Avoid* using it for a module |
| **module** | a part of a service with its own tables and a strict border, which could become a service later: *files*, *translations* |
| **modular monolith** | one deployed service made of modules with hard borders: our backend ([architecture](architecture.md#what-kind-of-architecture-this-is)). *Avoid:* hybrid, which says less |
| **monorepo** | one repository holding every system, each still built and deployed on its own |

## Callers and requests

| word | meaning |
|---|---|
| **caller** | whatever calls our API: the front end (our mobile app first), later outside clients, and the command-line tool |
| **front end** | the app people use. It talks to our backend directly and uploads files straight to storage. Its own design is out of scope |
| **guest identity** | who a user is before accounts exist: one per app install, given by the backend, with a token. It is the turn key |
| **operator** | us, with an operator key: may see all requests and rerun many at once |
| **upload link** | a signed, expiring link that lets a client write one file straight into object storage, at a place we chose |
| **business logic** | accounts, plans, payments, and who may use GPU. Not designed yet; it will be added to the requests service ([not-now](not-now.md)) |
| **request** | what a caller asked for: one file or video, a mode, one or more sources |
| **processing** | the first real piece of work: from audio to recited words, caption breaks and times |
| **translation** | the second: the text of one source for a processing result |
| **source** | a named, published translation, such as Yusuf Ali. *Avoid:* language, when the source is meant |
| **mode** | CPU or GPU, chosen by the caller for each request |
| **failed request** | a request that ended without a result, with a reason such as `gpu_unavailable`. Kept in one list until it is rerun |
| **rerun** | running a failed request, and its job, again, when asked through the API: a user their own, an operator one or many |

## Jobs

| word | meaning |
|---|---|
| **job** | one piece of background work kept by the job system. *Avoid:* task |
| **processing job** | the special kind of job: processing one piece of audio on CPU or GPU, shared by every request for that audio |
| **background job** | any ordinary job that is not processing: extracting audio, e-mail, push notifications. *Avoid:* standard job, task |
| **kind** | what a job does, such as `process`, `extract` or `email`. Each kind has its own rules, and one queue or several |
| **key** | what makes two jobs the same: the same key is always the same job |
| **attempt** | one try of a job on one place |
| **failed job** | the job system's side of a failure: a job that gave up, kept with its reason |
| **queue** | the waiting jobs of one kind and, for processing, one mode |
| **turn key** | what jobs share turns by: the user's guest identity (later their account), set by the backend, never by the client. The job system calls it a *fairness key* |
| **daily GPU limit** | what all Modal accounts together may spend in a day; when used up, GPU requests fail with `gpu_daily_limit` until midnight UTC |
| **moved job** | a CPU job passed to the GPU because the CPU queue was overwhelmed and the GPU side idle |
| **notification** | a message to a person (e-mail, push), sent by a background job |
| **event** | a message between our systems, such as "request done" |

## Workers and machines

| word | meaning |
|---|---|
| **worker** | any program plugged into the job system that runs jobs |
| **CPU agent** | the processor's worker on a node |
| **GPU worker** | the processor's worker for one Modal account. It runs on our side and makes one Modal call for each job |
| **background worker** | a worker on our side for background jobs |
| **place** | room for one job on a worker: an engine process, or a GPU. The job system calls it a *slot* |
| **placer** | the part of the job system that decides which processing job goes to which place |
| **node** | one of our own CPU servers. *Avoid:* worker node |
| **GPU account** | one Modal account with our app on it |
| **container** | a machine Modal starts for our work and removes afterwards |
| **cold start** | starting a container when none is running |
| **snapshot** | a saved copy of a loaded container's memory, which makes a cold start fast |
| **idle wait** | how long a container stays after its last job, in case another arrives |
| **engine process** | one process with the models loaded, working on one job at a time |
| **pool, slot, fairness key, overflow rule, warm hint** | the job system's general names for mode, place, turn key, CPU-to-GPU moves and "probably has a container running" ([job-system](job-system.md#its-concepts)) |

## Files and results

| word | meaning |
|---|---|
| **video** | one identity grouping the files of one recording, for the app: at most one raw video, one separated audio and one video without sound. Processing works on one file, never on a video as a whole ([0088](decisions.md#the-three-systems)) |
| **raw video** | the video as the user made it, with its sound |
| **working audio** | the 16 kHz mono sound we make from a file: what the engine hears |
| **captions** | the pieces of recitation shown one after another, each with its times |
| **build** | the exact engine code and models that made a result |
| **current build** | the one engine build that gets work; changed at a release |
| **mark** | a progress mark: the engine finished something it can count, such as one window of audio |
| **shell / core** | shell: the engine's settings, state and files. Core: the decoding and repair logic that makes it accurate |
