# Glossary

One word for each idea. Where other words are common, the row says which to avoid.

## The three systems

| word | meaning |
|---|---|
| **quranp services** | the door for callers and the flow of each request: today one service, *requests*, holding the *files* and *translations* modules ([0063](decisions/0063-three-systems.md)) |
| **job system** | our own system for all background work, reusable in other projects; working name **Jobline** ([job-system](design/job-system.md)). *Avoid:* jobs service, queue service |
| **processor** | the system that runs the engine: the engine, the CPU agent on each node, and the GPU side on Modal. It takes processing jobs from the job system and knows nothing about requests or callers. *Avoid:* worker node, engine service |
| **service** | a separate program with its own data, reached over the network. *Avoid* using it for a module |
| **module** | a part of a service with its own tables and a strict border, which could become a service later: *files*, *translations* |

## Callers and requests

| word | meaning |
|---|---|
| **caller** | whatever asks for processing. Only our own business backend ([0063](decisions/0063-three-systems.md)); a command-line tool until it exists |
| **business logic** | accounts, plans, payments, and who gets CPU or GPU. Not designed yet ([later](later.md)) |
| **request** | what a caller asked for: one file or video, a mode, a source |
| **processing** | the first real piece of work: from audio to recited words, caption breaks and times |
| **translation** | the second: the text of one source for a processing result |
| **source** | a named, published translation, such as Yusuf Ali. *Avoid:* language, when the source is meant |
| **mode** | CPU or GPU, chosen by the caller for each request |
| **orchestrator** | what leads one request through its steps: the *requests* service |

## Jobs

| word | meaning |
|---|---|
| **job** | one piece of background work kept by the job system. *Avoid:* task |
| **processing job** | the special kind of job: processing one piece of audio on CPU or GPU, shared by every request for that audio |
| **background job** | any ordinary job that is not processing: extracting audio, e-mail, push notifications. *Avoid:* standard job, task |
| **kind** (of a job) | what a job does, such as `process`, `extract` or `email`; each kind has its own queue and rules |
| **key** (of a job) | what makes two jobs the same; the same key is always the same job |
| **attempt** | one try of a job on one machine |
| **failed request** | a request that ended without a result, such as `gpu_unavailable`; kept in one list until it is rerun ([0064](decisions/0064-failed-jobs-kept-for-rerun.md)) |
| **failed job** | the job system's side of it: a job that gave up, kept with its reason |
| **rerun** | running a failed request (and its job) again, one or all, when the caller asks through the API |
| **queue** | the waiting jobs of one kind (and, for processing, one mode) |
| **turn key** | what jobs share turns by, usually one user; given by the caller, opaque to us |
| **moved job** | a CPU job passed to the GPU because the CPU queue was overwhelmed and the GPU side idle |
| **notification** | a message to a person (e-mail, push). Sent by a background job |
| **event** | a message between our systems, such as "request done" |

## Workers and machines

| word | meaning |
|---|---|
| **worker** | any program plugged into the job system that runs jobs |
| **CPU agent** | the processor's worker on a node |
| **GPU worker** | the processor's worker for one Modal account, on our side; one Modal call for each job |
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
| **pool, slot, fairness key, overflow rule, warm hint** | the job system's general names for mode, place, turn key, CPU-to-GPU moves and "probably has a container running" ([job-system](design/job-system.md#its-concepts-and-what-quranp-makes-of-them)) |

## Files and results

| word | meaning |
|---|---|
| **video** | what a user made: up to three files that belong together (raw video, separated audio, video without sound) |
| **raw video** | the video as the user made it, with its sound |
| **working audio** | the 16 kHz mono sound we make from a file; what the engine hears |
| **captions** | the pieces of recitation shown one after another, each with its times |
| **build** | the exact engine code and models that made a result |
| **current build** | the one engine build that gets work; changed at a release |
| **shell / core** | shell: the engine's settings, state and files. Core: the decoding and repair logic that makes it accurate |
