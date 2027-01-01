# The processor

The system that runs the engine. Its workers take processing jobs from the [job system](job-system.md), run the [engine](engine.md), store the result and report it. It knows nothing about requests, files, users or callers: a job gives it a place in storage to read the working audio from, the options, and a place to write the result.

All its workers plug in the same way, through the [worker protocol](contracts/worker-protocol.md), built on the job system's Python worker library. Adding a server or a Modal account means giving it a key and starting it; there is no fixed order of accounts.

| | CPU agent | GPU worker |
|---|---|---|
| runs | on each CPU node | on our always-on server, one per Modal account |
| serves | processing, CPU mode | processing, GPU mode, and moved CPU jobs if allowed |
| its places | its engine processes (2 per node) | the account's GPUs, up to its limit; one job per container for now |
| runs a job | in one of its engine processes | as one Modal call |
| progress comes from | the engine process | Modal's queue, where the call drops its marks |
| stops a job | asks the engine, then ends the process | cancels the call |
| holds back when | short of memory | the account is at its limit, out of credit, or failing |

## CPU nodes

A node is one of our own servers. It runs a small **agent** and two engine processes with their models loaded.

* **Places:** 2 jobs at a time on a 4 vCPU / 16 GB server, the best value measured (F1). It is a setting per server, so a bigger machine can have more.
* **Each engine process is a place and asks only when it is free.** A slow or busy server therefore takes less by itself, and one that dies simply stops asking.
* **An engine runs in a process of its own**, started by the agent, and is told what to do over a pipe. It can run out of memory, crash or hang without taking the agent or the other job along, and when the agent dies it ends too. It gets none of the agent's keys.
* **A stop** is passed on to the engine, which ends at its next mark and keeps its models. One that hasn't stopped after 15 s is ended, and the log says where it hung: Jobline gives the job to somebody else 30 s after it asked, and the agent can hear of that 10 s late. When a process ends with its job, a new one is started at once; one that ends while it has nothing to do is replaced with the next job. A job goes to an engine that is ready, if there is one, and otherwise waits.
* **An agent whose engine can't be started, three times in a row, ends itself** and hands its jobs back, because it would fail one waiting job after the other. So does one that storage refuses: at once if it has stored nothing yet, because then its key is wrong, and otherwise with the third job in a row.
* **It says hello before its engines are loaded,** so that Jobline knows that somebody is there, and asks for its first job when all are ready. Otherwise a slow start would fail the waiting requests with `cpu_unavailable`.
* **Connections go outwards only.** A node needs no open port, and we hold no login to it.
* **What it tells us:** its engine build, CPU type, free places and free memory, and the CPU time taken away by the cloud host. It gets only jobs it can run.
* **Adding one:** install the engine package and the model bundle, give it a key, start the agent. It registers itself.
* **Removing one:** tell it to stop taking work, let it finish, switch it off.
* **The fleet is changed by hand** when the timing records say so. Growing and shrinking automatically is not designed.

**Its settings,** beside those that every worker has: `QURANP_BUNDLE`, the folder of the models; `QURANP_SLOTS`, how many engines and so how many jobs at once; and for each engine `QURANP_ENGINE_THREADS`, `QURANP_ENGINE_MEMORY` and `QURANP_ENGINE_PRECOMPILE` ([what they mean](engine.md#settings)). With two engines on 16 GB, 10 GB for each is a good limit: one that takes more ends itself with a word about it, before Linux ends whichever it likes.

**One job,** in the order of its [marks](contracts/events.md): `fetching` the working audio, and waiting for the engine if it has just been started again; `listening`, `repairing` and `placing_captions` in the engine; `storing`. The agent adds `made_by` to what the engine found, checks it against the contract, stores it at a place that only this attempt uses, and then reports it. While storage is away it keeps a result for 10 minutes, because that cost up to half an hour of work; working audio it can't fetch for 100 s fails the try.

| it fails with | when | another try? |
|---|---|---|
| `storage_unavailable` | storage didn't answer for so long | yes |
| `storage_refused` | storage refuses the agent, which has stored results before. A result is offered again for a minute first | yes |
| `working_audio_missing` | the working audio is gone. It has to be made again from the file | no |
| `unusable_audio` | it isn't working audio | no |
| `out_of_memory` | no room for the recording or for one of the models | yes |
| `internal_error` | the engine failed, or its process died | yes |

**To watch:**

* **The current AWS server is a poor choice for real users.** It is a burstable type and slowed down 2–3× after long loads. Real candidates should be priced and timed first (M4).
* **A new CPU type must prove itself** by reproducing known results before it takes real jobs. The arithmetic is pinned so that different CPUs agree, but this is checked, not assumed.
* **Memory:** the operating system keeps the main model in memory once for all engine processes, so each further process costs about 1 GB plus what its job needs (F34, F11).

## GPU workers and Modal

**Modal runs GPU mode and nothing else.** Each Modal account has the same engine function deployed and a **GPU worker** of its own on our side.

**On Modal there is only processing.** A call receives a link to the working audio and the options, processes, and returns the result. Along the way it drops its progress marks into Modal's own queue (F38), under the attempt number. The container never contacts our services, holds no key to them, and decides nothing.

| | where |
|---|---|
| asking for work, saying whether a container is probably running | the GPU worker |
| starting the call, saving its ID | the GPU worker |
| progress and signs of life | the GPU worker, from Modal's queue |
| noticing a hang, cancelling | the GPU worker cancels the call (F22) |
| storing the result in object storage, then reporting it | the GPU worker |
| credit, limits, health of the account | the GPU worker |
| processing, nothing else | Modal |

**Why this is safe for credit.** Each call ends with its job, and has a time limit fitted to its recording. A mistake on our side costs one job at most, never a container left running. When there is no work, nothing runs on Modal.

**If the GPU worker restarts,** it finds its running calls again through their saved IDs, and their progress in Modal's queue, which keeps items for a day. If it dies between starting a call and saving its ID, that one call runs with nobody following it; its job is given out again, and the cost is one job's worth of GPU time. That is rare, and much simpler than preventing it. Meanwhile new work goes to the other accounts.

### No paying for idle containers

* **Nothing is kept warm.** With no jobs there are no containers.
* **The idle wait** is a setting per account and starts at the minimum: 5 s, so a container is gone about 17 s after its last job (F8).
* **The next job then starts from the memory snapshot** in about 7 s (F6).
* **A deploy ends with a few test requests**, so the slow first starts after a deploy (F7) are never felt by users.
* **One job per container, for now.** At launch traffic a second place would rarely be used: it needs about 30 s to load after a cold start (F9), and a container stops 5 s after its last job. Revisited when GPU traffic is steady or the engine shares its models ([not-now](not-now.md#choices-to-revisit)).

### Looking after an account

* **Limits:** how many calls may run at once (8 to start; the Starter plan allows 10, F20).
* **Credit:** it counts what each call costs and corrects that daily against Modal's figures. It stops asking for work shortly *before* the credit ends (at 95 %). It reports each call's cost with `finish`, which the job system adds up for the daily GPU spending limit ([queues](queues.md#the-daily-gpu-spending-limit)).
* **Health:** after repeated failures, or a broken deploy, it asks for no work for a while and an alert is sent. The other accounts carry on.

### How many accounts

The system works with one, and more can be added.

| reason for another account | how strong |
|---|---|
| **backup**, if one is blocked or runs out | strong: it already happened once |
| **credit**: $30 a month each on the Starter plan | real, but Modal can restrict free use and suspend accounts ([research](../origin-docs/research/modal.md)). It must never be what keeps the service alive |
| **more GPUs at once** | weak for a long time: one Starter account allows 10 GPUs, over 300 hours of audio per hour |

**To watch:** snapshots with a GPU are experimental at Modal; if they went away, cold starts would be several times longer. Modal may rarely interrupt a container (F23); the call fails and its job is given out again.

## Releasing a new engine build

A new engine build can make captions worse without any error appearing, so a release is built around catching that, across every node and every Modal account.

**One current build.** The job system has one setting, the current build, and a place gets work only if it runs that build. A job never runs on old code by accident; waiting jobs aren't tied to a build; switching, and switching back, is changing one setting.

1. **Check offline.** Old and new run over the test recordings on the same machine, and no recording may get worse ([engine](engine.md#how-the-engine-moves)).
2. **Prepare it everywhere, beside the old one.** One command uploads the model bundle, deploys the new build to every Modal account, and installs it on every node. Places with the new build say hello but get no work yet. An account whose deploy failed simply has no places with the new build, and the command says which one.
3. **Test it for real.** One short recording on a CPU node and in every Modal account, compared with the known result (about a cent per account).
4. **Shadow run** (optional, small share). Some real jobs also run on the new build; nobody sees those results; the captions are compared. At first launch this adds little.
5. **Switch** the current build. Old places finish what they are doing and get nothing more. CPU agents restart their engine processes on the new build; GPU containers end as usual.
6. **Keep the previous build installed** for a while, so going back is the setting again.

Raising the minimum accepted version of old results is a separate choice ([engine](engine.md#versions)).
