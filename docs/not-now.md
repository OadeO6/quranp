# Not now: later, to revisit, risks, to measure

Things we know will come but deliberately don't design now, choices made on purpose with a known price, what could hurt us, and what is left to measure. None of the ideas here is a decision.

## Open for the owner

Nothing at the moment. Last answered: who may choose GPU before plans exist: anyone, within a daily GPU spending limit ([0070](decisions.md#queues-and-placing)).

## Before the first production deploy

Until then an update of Jobline may stop the old program first ([0107](decisions.md#the-job-system)). Before it, an older and a newer version have to work side by side again, and these checks are due. The code for it is there; some of them passed on earlier states of it.

* The older and the newer program on one database, both ways: no job lost, none run twice, no release that overtakes its job; also while both lead for a moment.
* The older client and worker libraries with the newer server, and the other way round.
* `jobline migrate` beside the older program at work, with 100,000 and 300,000 jobs waiting: no lock that keeps others waiting for much longer than a second.
* The first update after that with both versions running, as [operations](operations.md) describes it.

Not about versions, but not needed before that either:

* **Handing out, settling and draining timed with 30,000 and more waiting, on a machine like the one in production.** Until then the tests that count pages and statements show that the cost doesn't grow with the backlog; a time taken on the busy machine we build on says more about that machine.
* **A planted fault that nobody tried:** a server that counts the workers' silence from before its checks at the start, and not from when it is ready. If the checks take longer than 5 s, silence counts anew anyway, so it would call a worker lost 5 s early at most.

## Business logic

Accounts, plans, free minutes, payments, per-user limits, and who may use GPU once plans exist (until then: [0070](decisions.md#queues-and-placing)). The owner has confirmed payments will come, in a later step. It will be a module of the requests service, our main backend, and become a service of its own only if building the full app shows the need ([0067](decisions.md#the-three-systems)).

**What the system already offers for it:** CPU or GPU per request, a guest identity per app install that accounts can attach to, the length and time used of every request, and a stop for each request. Business logic can be built on these without changing anything inside.

Ideas from 2026-12-21, for whoever starts on it:

* **Accounts:** people start as guests, which the backend now supports, and sign in later. Apple expects apps without significant account features to work without a login ([store rules](../origin-docs/research/app-stores-and-sign-in.md)).
* **Limits:** count minutes of audio, with a minimum per recording. On CPU our cost follows the length; a short GPU job at low traffic costs almost the same whatever its length.
* **A new person's first recording on the GPU**, for a fast first impression, at about $0.01.
* **Reports of wrong captions** from users, as material for improving the engine.
* **Below roughly 400 recordings a day**, sending everything to the GPU costs less than renting one CPU server ([facts](facts.md#estimates-cost-and-scale)).
* **Checking that a request comes from a genuine copy of the app** (Apple App Attest, Google Play Integrity), now that the app calls us directly.

## Later for the backend

* **Push notifications** when a request is done or failed, as a `push` background job, once the app registers a device token.
* **A live progress stream** (server-sent events) if asking every few seconds ever costs too much.
* **Webhooks for outside clients** with a server, and keys for them.
* **Splitting a module out** of the requests service: the business logic, or *translations* when many viewers read captions.

## Deleting a user's data

**Not for now** (owner, 2026-12-23). Nothing is deleted, automatically or on request.

It will be needed before the apps launch: Apple and Google require account deletion inside the app, and Google also a web page for it. Because results are reused across users, some of what we hold is shared. The proposal, kept for when it is designed:

* delete the user's files (raw video, separated audio, silent video) and their request records;
* delete the working audio, which is the person's voice, unless another remaining file has the same audio;
* keep the processing result (captions and times), which holds no personal data and may serve other users.

## Social platform

Not designed ([0014](decisions.md#scope-and-way-of-working)). How knowing about it shapes what we do now:

| what we know about it | what we do now |
|---|---|
| every posted video is processed | nodes and accounts can be added without changing the design |
| many people watch each video | a result is stored once and never changes, so it can be handed out any number of times |
| viewers speak many languages | the language is chosen after the expensive work |
| the same recitations are posted again and again | results are reused by audio, not by user or product |
| many videos may contain no recitation | an early exit is the first engine speed idea ([engine](engine.md#speed-ideas)) |
| it is a second product | the system doesn't assume the mobile app is its only product |

Ideas set aside on 2026-12-21 because they belong to the platform: serving captions to viewers through a CDN in a compact format; preparing the most common languages at publishing time; recognising the same recitation after it was re-encoded or trimmed.

## Permission for translations

Only two of the engine's sources are cleared for commercial use, both English (F28). Before charging money, the engine's `docs/LICENCES.md` must be gone through again.

## Choices to revisit

Chosen on purpose for now, each with its price and the sign that should bring it back.

| choice | its price | come back when |
|---|---|---|
| **Running containers first, across accounts, is a guess** | a wrong guess makes a job wait about 7 s for a cold start; no credit lost | monitoring shows many cold starts while another account had a container running |
| **One job per GPU container** | under steady traffic about 1.5 times the GPU cost per hour of audio | GPU traffic is steady, or the engine runs two jobs in one process with shared models |
| **CPU jobs move to the GPU only when it is completely idle** | with steady GPU traffic, nothing would ever move. Since moved jobs never share a container, "no GPU job waiting" would then be enough | GPU traffic is steady |
| **CPU servers are added by hand** | someone has to watch the waiting times | the fleet needs changing more than about once a month |
| **One of each program, one database server** | a failure stops new work until it is back | before any social platform |
| **Moving a job costs a row for each of its holders** ([0102](decisions.md#the-job-system)) | with 20,000 people waiting for one recording it can't move any more: whoever asks for it in the other mode gets a 503, and those whose mode can't work aren't told. Other jobs aren't held up. The way out: keep where a job is wanted once for each job and pool, in a small table, so that a move changes as many rows as there are pools | before the expected number of people waiting for one recording at the same moment nears a few thousand |
| **The extract worker believes the audio hash that the shut-in process answers** ([0094](decisions.md#the-three-systems)) | a decoder that a file has taken over could name another recording's sound, and its working audio would take that one's place. To check it, the worker itself would have to decode the file, outside the walls, or start a second shut-in process | files of strangers come in from a public app |
| **Fetching a file for extraction may take 100 s, whatever its size** | the largest accepted, 2 GB, needs 20 MB/s all the time; on a slower line it fails with `storage_unavailable` although storage is well | files over 1 GB are seen, or the extract worker runs somewhere with a slow line to storage |
| **The command-line tool keeps some things simple** ([requests](requests.md#trying-it-without-any-app)) | exit code 1 means a failed request, a refusal and a backend that is away alike; closing the terminal window doesn't stop the request, as Ctrl-C does; while a new server is asked for a guest's token, commands for other servers wait; a disk that fills up just then leaves a file with tokens behind, readable by its owner only | others than us use it, or scripts depend on it |
| **No broker for jobs** | – | a kind sustains more than about 100 jobs a second, or the queue database strains: switch that kind to NATS JetStream |
| **No message broker between systems** | – | more systems need to hear the same events |
| **More Modal accounts** | – | open: one account allows 10 GPUs, far beyond early needs; more are useful as backup and for credit, not speed |

## Risks

Worst first.

| risk | why it is real | what we do |
|---|---|---|
| **Accuracy is lost while moving the engine** | about 30 repair passes tuned over 30 rounds; much of it lives only in the code | three steps, captions identical after the first two ([engine](engine.md#how-the-engine-moves)) |
| **A wrong caption reaches users** | the engine has known unsolved cases (its `docs/ISSUES.md`) | pass its warnings and `check_advised` on with every result; the exact build is recorded |
| **Modal suspends an account or changes its terms** | one account already ran out; free use can be restricted | never depend on one account; alerts when one pauses |
| **A GPU outage turns into failed requests** | when no Modal account can work, GPU requests fail clearly; they never run on CPU by themselves | several accounts plug in; failed requests can be rerun, or resent in CPU mode by the caller |
| **The job system's failure handling has bugs** | we write it ourselves | the pretend worker and kill tests from the first version; the proven Postgres layout; if bugs keep coming back, a ready-made orchestrator is the way out |
| **The queue database strains under load** | Postgres has known limits as a queue | the proven layout; nothing else on that database; health measured; load test M7; a broker per kind when needed |
| **The public API is abused** | the app calls us straight from phones: someone can script GPU requests or fill storage with uploads | limits per guest and per address; upload links for one place and a declared size; a daily GPU spending limit ([0070](decisions.md#queues-and-placing)); app attestation later |
| **Cold starts get slow** | snapshots with a GPU are experimental at Modal | the idle wait is a setting; start times are in the job records |
| **Captions late against the video** | a client that separates the audio badly shifts it up to 161 ms, and we can't see it (F29) | tell client developers how to separate it ([requests](requests.md#how-the-client-separates-the-audio-matters)) |
| **Storage keeps growing** | nothing is deleted, and videos are large (F30) | watch it; most of it is raw video |
| **A program or the database server goes down** | there is one of each | jobs survive a restart; looked at again before any social platform |
| **Too much time goes into running the systems** | three systems to run, update and connect | one service inside quranp, one small server, one command to start everything |
| **Translations and paid use** | only 2 of 16 sources are cleared commercially (F28) | licences checked again before charging |
| **The design turns stiff** | documents tend to become law | each decision keeps what would change our mind ([decisions](decisions.md)) |

## To measure

None of these is done.

| # | measure | decides | cost |
|---|---|---|---|
| M1 | how often a quick "is there any recitation?" check would miss a real one | the early exit | free |
| M2 | two jobs in one process on a GPU: do they slow each other down? | how the models are shared | needs the new engine shell, then some Modal credit |
| M3 | time and memory for translations with all sources loaded (three are measured, F26) | how *translations* loads them | free |
| M4 | price and speed of real CPU server candidates, with identical captions | the CPU side, and F25 | a few server hours |
| M5 | how well audio length predicts a job's time | waiting times shown, the "overwhelmed" check | free, from records we have |
| M6 | how much a GPU job slows down when it shares a container | going back to two jobs per container | some Modal credit; ask the owner first |
| M7 | how many jobs a second the job system's Postgres layout takes on our database server before claims slow down | when to switch a kind to the broker | free: a load test with the pretend worker, once Jobline runs |
