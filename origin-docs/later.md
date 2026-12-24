# Later

Things we know will come and are deliberately **not** designing now ([decision 0039](decisions/0039-focus-request-to-result.md)). Ideas are kept here so they aren't lost. None of them is a decision.

## Business logic of the backend

Accounts, plans, free minutes, payments, spending limits, and who gets CPU or GPU. The owner has confirmed that payments will come, in a later step.

Ideas from 2026-12-21, for whoever starts on this:

* **Accounts:** let people start as guests and sign in later. Apple expects apps without significant account features to work without a login. → [store rules](research/app-stores-and-sign-in.md)
* **Limits:** count minutes of audio, with a minimum per recording. On CPU our cost follows the length; a short GPU job at low traffic costs almost the same whatever its length.
* **A new person's first recording on the GPU**, for a fast first impression, at about $0.01.
* **A daily limit on GPU spending**, so that a bug or abuse can't empty the credit.
* **Reports of wrong captions** from users, as material for improving the engine.
* **Below roughly 400 recordings a day**, sending everything to the GPU costs less than renting one CPU server. → [scale-and-cost](context/scale-and-cost.md)

**What the processing system already offers for all this:** CPU or GPU per request, a turn key per user, the length and time used of every request, and a stop for each request. Business logic can be built on these without changing anything inside.

## Deleting a user's data

**Not for now** (owner, 2026-12-23: "no deletion for now"). Nothing is deleted, automatically or on request ([0037](decisions/0037-nothing-deleted-automatically.md)).

It will be needed before the apps launch: Apple and Google require account deletion inside the app, and Google also requires a web page for it ([store rules](research/app-stores-and-sign-in.md)). Because results are reused across users ([0009](decisions/0009-never-process-twice.md)), some of what we hold is shared. The proposal engineering made, kept here for when it is designed:

* delete the user's files (raw video, separated audio, silent video) and their request records;
* delete the working audio, which is the sound of the recording and so the person's voice, unless another remaining file has the same audio;
* keep the processing result (captions and times), which holds no personal data and may serve other users' requests.

## Social platform

→ [social-platform-in-mind](context/social-platform-in-mind.md)

## Permission for translations

Only two of the engine's sources are cleared for commercial use, both English (F28). The engine already has a default source and rules for the rest. Before charging money, its `docs/LICENCES.md` should be gone through again.

## Engineering choices to revisit

Chosen on purpose for now, with a known price. Each has the sign that should bring it back.

| choice | its price | come back when | since |
|---|---|---|---|
| **Running containers first, across Modal accounts, is a guess** ([0057](decisions/0057-gpu-workers-on-our-side.md)) | a wrong guess makes a job wait for a cold start, about 7 s; no credit lost | the monitoring shows many cold starts while another account had a container running | 2026-12-22 |
| **One job per GPU container** ([0058](decisions/0058-one-job-per-gpu-container.md)) | under steady traffic about 1.5 times the GPU cost per hour of audio | GPU traffic is steady, or the engine can run two jobs in one process with shared models | 2026-12-22 |
| **CPU jobs move to the GPU only when it is completely idle** ([0006](decisions/0006-cpu-to-gpu-moves.md), Q3) | with steady GPU traffic, nothing would ever move | GPU traffic is steady | 2026-12-21 |
| **CPU servers are added by hand** ([cpu-nodes](design/cpu-nodes.md)) | someone has to watch the waiting times | the CPU fleet needs changing more than about once a month | 2026-12-21 |
| **One of each service, one database server** ([failures](design/failures.md)) | a failure stops new work until it is back | before the social platform | 2026-12-21 |
| **No broker running for jobs** ([0061](decisions/0061-job-system-storage-and-broker.md)) | – | a kind sustains more than about 100 jobs a second, or the queue database strains: switch that kind to NATS JetStream | 2026-12-23 |
| **No message broker** ([services](design/services.md)) | – | more services need to hear the same events | 2026-12-21 |
