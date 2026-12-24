# Design: how each part works

*Summary page. The linked files hold the details, and they win if something here disagrees.*

Each file describes our current take on one topic and links to the decisions behind it. How sure we are: **firm** = reasoned through and backed by the owner or by measurements; **likely** = a good argument, not tested; **rough** = needs more thought.

## The system

| file | in one line | how sure |
|---|---|---|
| [orchestration](orchestration.md) | **start here**: from request to result, with two real pieces of work | firm |
| [services](services.md) | three systems (quranp's requests service, the job system, the processor), what plugs into them, and their languages | firm |
| [processing-interface](processing-interface.md) | what a caller can ask, and what comes back | likely |
| [files](files.md) | raw video, audio, working audio; nothing deleted automatically | firm |
| [intake-and-reuse](intake-and-reuse.md) | recognise the audio first, and reuse any result we already have | firm |
| [progress-and-timing](progress-and-timing.md) | progress, time spent and stuck jobs, from one list of events | likely |
| [monitoring](monitoring.md) | the whole system at a glance, and the quality of results | likely |
| [consistency](consistency.md) | writing to two places without them disagreeing: outbox, idempotent receivers, files before pointers | firm on the rules |
| [hosting](hosting.md) | where it runs, backups, updates | likely |
| [access-and-secrets](access-and-secrets.md) | keys for callers, workers and services | likely |
| [repository](repository.md) | one repository, strict borders | likely |
| [testing](testing.md) | a pretend worker, killing things on purpose, one real run per deployment | likely |

## Running jobs

| file | in one line | how sure |
|---|---|---|
| [queues](queues.md) | CPU and GPU queues; people before background work; users take turns | firm on the split, likely on the rest |
| [job-system](job-system.md) | our own job system, built to be reused by other projects: general concepts, standard interfaces | firm on the aim, likely on the details |
| [jobs-service](jobs-service.md) | **the heart**: how quranp uses the job system: one placer, how the next job is chosen, GPU workers on our side, time limits | likely |
| [cpu-nodes](cpu-nodes.md) | our servers, plugged in as workers | likely |
| [gpu-accounts](gpu-accounts.md) | Modal: any account plugs in; nothing kept warm; running containers first | firm on the rules, likely on the mechanism |
| [cpu-to-gpu-moves](cpu-to-gpu-moves.md) | a limited way out when the CPU queue is overwhelmed | firm on the rule, likely on the mechanism |
| [failures](failures.md) | what breaks and what happens then | likely |

## The engine and its results

| file | in one line | how sure |
|---|---|---|
| [engine-package](engine-package.md) | an engine with two calls, `process` and `translate` | firm on the two calls, rough on the details |
| [engine-running](engine-running.md) | progress marks, stopping, sharing the models | likely; sharing must be measured |
| [engine-move](engine-move.md) | new shell, carefully carried core, in three checked steps | firm |
| [engine-speed-ideas](engine-speed-ideas.md) | what might make it cheaper, and what was already rejected | ideas only |
| [results-and-versions](results-and-versions.md) | what is stored, and which engine made it | likely |
| [releases](releases.md) | one current build, installed everywhere first, then switched | likely |
