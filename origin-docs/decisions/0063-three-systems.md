# 0063. Three systems: quranp's requests service, the job system and the processor

| status | decided by | date | how sure |
|---|---|---|---|
| current; replaces [0048](0048-four-services.md) | owner | 2026-12-23 | firm |

**Situation.**

* [0048](0048-four-services.md) cut quranp into four services: requests, files, translations and jobs.
* Engineering then proposed merging requests, files and translations, because they are small, all Python and released together.
* The owner agreed, and added that there are "at least two systems of their own": the job system, and the part that runs the engine.
* The owner also confirmed that only our own backend calls the processing API.

**Decision.**

| system | what it is | language |
|---|---|---|
| **quranp services** | one service, **requests**: the only door for callers, and the flow of each request. *Files* and *translations* are **modules** inside it, each with its own tables and a strict border | Python, FastAPI |
| **the job system** (working name **Jobline**) | all background work, reusable in other projects ([0060](0060-reusable-job-system.md)) | Go server; Python libraries |
| **the processor** | the engine and everything that runs it: the CPU agent on each node, our Modal function, and the GPU worker that drives it. It takes processing jobs from the job system and knows nothing about requests, files, users or callers | Python |

* Each system has its own folder, its own versions and its own database. All are in the quranp repository for now. The job system moves to a repository of its own when a second project uses it.
* **The only caller** of the processing API is our own business backend. Outside access, if it ever comes, goes through it.

## Why

* **The borders that matter stay hard.** What callers want, how background work is handed out, and how the engine is run change for different reasons, at different speeds, and in different languages.
* **Inside quranp, three small Python services cost more than they gave.** They needed HTTP calls between them and messages that had to be kept in step with each database ([consistency](../design/consistency.md)). As modules, a request, its file and its translation change in one database transaction.
* **The processor is the most valuable and most delicate code**, the engine. As a system of its own it can be released, scaled and tested apart, and the job system never needs to know it is about the Quran.
* **One internal caller** keeps keys, quotas and billing out of the processing system.

## Other options

* **Four services ([0048](0048-four-services.md)):** more connections that can fail, for no gain at our size.
* **Everything in one program:** quick to start, but it would tie the engine, the job system and the door into one release and one language.
* **The processor inside quranp's services:** the engine's memory and CPU needs would be mixed with the door's, and the job system would be the only thing kept apart.

## What it costs us

* Modules only stay separate if we respect their borders. Automatic checks enforce that a module doesn't use another's tables.
* *Translations* will probably have to move out when the social platform brings many viewers. That move should be planned, not discovered.

## Would change our mind

* A module needing a different language, its own scaling or its own releases. Then it becomes a service.
* Outside callers becoming a business goal. Then the door needs keys, quotas and usage records of its own.

## See also

* [design/services.md](../design/services.md)
* [design/repository.md](../design/repository.md)
* [design/job-system.md](../design/job-system.md)
