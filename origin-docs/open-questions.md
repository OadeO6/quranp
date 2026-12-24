# Open questions

When one is answered, record the answer in a decision or design file, and move the question to "Answered" with a link. Numbers are never reused.

## For the owner

| # | question | why it matters | our suggestion |
|---|---|---|---|

## For engineering

| # | question |
|---|---|

## To measure

None of these is finished.

| # | measure | decides | cost |
|---|---|---|---|
| M1 | how often a quick "is there any recitation?" check would miss a real one | the early exit | free, on our own machine |
| M2 | two jobs in one process on a GPU: do they slow each other down? | how the models are shared ([engine-running](design/engine-running.md)) | needs the new engine shell, then some Modal credit |
| M3 | time and memory for translations with all sources loaded (three are measured: F26) | how the *translations* module loads them | free |
| M4 | price and speed of real candidates for CPU servers, with identical captions | the CPU side, and F25 | a few server hours |
| M5 | how well audio length predicts the time a job takes | waiting times shown, moving jobs | free, from records we have |
| M6 | how much a GPU job slows down when it shares a container | decisions 0008 and 0021 | some Modal credit; ask the owner first |
| M7 | how many jobs a second the job system's Postgres layout takes on our database server before claims slow down | when to switch a kind to the broker ([0061](decisions/0061-job-system-storage-and-broker.md)) | free: a load test with the pretend worker, at building stage 2 |

## Answered

| # | question | answer |
|---|---|---|
| Q3 | Must the GPU side be completely idle before CPU jobs move? | yes, to start; it is a setting of the overflow rule (owner, 2026-12-23) ([cpu-to-gpu-moves](design/cpu-to-gpu-moves.md)) |
| Q26 | The job system's name? | working name **Jobline**; the final name is checked against existing projects before anyone outside sees it ([job-system](design/job-system.md)) |
| Q27 | Two services or four? | three systems: quranp's requests service (with files and translations as modules), the job system and the processor ([0063](decisions/0063-three-systems.md)) |
| Q28 | Who calls the processing API? | only our own business backend; outside access, if ever, goes through it ([0063](decisions/0063-three-systems.md)) |
| Q29 | May one user's request reuse the result made for another user's identical audio? | yes: a result holds no personal data ([0009](decisions/0009-never-process-twice.md)) |
| Q30 | How is a user's video deleted when its results are shared with others? | not for now (owner, 2026-12-23); the proposal and the store rules are kept in [later](later.md#deleting-a-users-data) |
| Q1 | What does the backend do at first launch? | not designed now; the focus is from request to result ([0039](decisions/0039-focus-request-to-result.md)) |
| Q2 | How long may a CPU job wait before the queue counts as overwhelmed? | a setting, starting at 5 min ([settings](specs/settings.md)) |
| Q4 | In what order should Modal accounts be used? | none: any account plugs in, and running containers are filled first ([0049](decisions/0049-workers-plug-in.md)) |
| Q5 | How much traffic is expected at first? | little, for the first app; the design doesn't depend on a number ([product and scope](context/product-and-scope.md)) |
| Q6 | How long are files kept? | until someone asks for their removal ([0037](decisions/0037-nothing-deleted-automatically.md)) |
| Q7 | What is the longest recording? | a setting, starting at 60 min, about the longest measured (F11) |
| Q8 | When everything is busy, refuse or queue? | queue, and show the expected wait; the caller decides ([queues](design/queues.md)) |
| Q9 | Where does the processing system run? | [hosting](design/hosting.md) |
| Q10 | Which language and framework? | for the processing system: [0043](decisions/0043-fastapi-thin-layer.md). The business backend's is open, and stays open |
| Q11 | How does a caller learn that a result is ready? | [0042](decisions/0042-ask-or-be-told.md) |
| Q12–Q15 | Charging, who gets the GPU, daily spending, free minutes | business logic, [later](later.md) |
| Q16 | Which translations are offered? | the engine's list of sources and its default; the caller names the source ([processing-interface](design/processing-interface.md)) |
| Q19 | Where should alerts go? | decided when we build it; each channel is a separate part ([monitoring](design/monitoring.md)) |
| Q21 | What does `cancel` do in the middle of processing? | asks it to stop, then ends the process; nothing is kept ([orchestration](design/orchestration.md)) |
| Q22 | In which language is *jobs* written? | Go. The team is fine with Go, Python, Rust and TypeScript ([services](design/services.md)) |
| Q17 | How are captions that run over a verse end, and quoted verses, shown? | a caption has a list of parts, and a mark for quotations ([processing-result](specs/processing-result.md)) |
| Q20 | Can the audio be extracted without fetching the whole raw video? | not worth it. In a video file, sound and pictures are stored in small alternating pieces, so the usual tools read nearly the whole file anyway. When the client sends the audio separately, the question goes away by itself |
| Q23 | How does a GPU container with two places get its jobs? | each place asks, like on a CPU server ([0054](decisions/0054-containers-ask-for-work.md)) |
| Q24 | Does a container started without a job restore as quickly? | no longer needed: containers aren't started without a job ([0057](decisions/0057-gpu-workers-on-our-side.md)) |
| Q25 | One job or two per GPU container? | one for now; to be revisited ([0058](decisions/0058-one-job-per-gpu-container.md)) |
| Q18 | Is a request from a genuine copy of the app? | business logic, [later](later.md) |

## Challenges

Disagree with something in these docs? Add it here: what, why, and how it could be settled.

| date | raised by | about | argument | outcome |
|---|---|---|---|---|
| 2026-12-23 | owner, then engineering | [0017](decisions/0017-postgres-for-jobs-and-queues.md), [0059](decisions/0059-all-background-work-is-jobs.md): building the queue and orchestration ourselves | the owner asked why we build it all ourselves. The earlier comparison missed Postgres-based orchestrators and Temporal's new priority and fairness ([research](research/orchestrators.md)). A ready-made orchestrator gives the leases, timeouts, tries, cancelling, restarts, schedules and dashboard we would otherwise write. Proposal: **Hatchet** for queues, dispatch and request flows. We keep the CPU→GPU mover, the reuse of finished results and the GPU worker's Modal handling, and check our hardest rules on it first when building starts | **settled 2026-12-23 by the owner:** we build our own, made reusable for other projects ([0060](decisions/0060-reusable-job-system.md)); no Hatchet trial |
| 2026-12-23 | engineering | [0048](decisions/0048-four-services.md), four services | requests, files and translations are all Python, released together, and small. As separate services they cost HTTP calls and stored events between them, and requests left half done when a call fails. Proposal: two services at first, *requests* (with files and translations as separate modules, each with its own tables) and *jobs*. Translations would be the first to move out, when the social platform brings many viewers. Extraction is no reason to keep *files* apart: it is a background job ([0059](decisions/0059-all-background-work-is-jobs.md)) | **settled 2026-12-23 by the owner:** two in quranp became one service with modules, and the processor is a system of its own ([0063](decisions/0063-three-systems.md)) |
| 2026-12-21 | engineering | [0002](decisions/0002-own-cpu-servers-modal-gpu.md), more accounts for more GPUs | one Starter account already allows 10 GPUs at once, far beyond early needs. Extra accounts make sense as a backup and for credit, not for speed | open; costs nothing now, since the design works with one account or several |
