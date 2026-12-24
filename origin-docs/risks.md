# Risks

What could hurt us, worst first.

| risk | why it is real | what we do about it |
|---|---|---|
| **Accuracy is lost while moving the engine** | about 30 repair passes tuned over 30 rounds; much of it lives only in the code | three steps, captions identical after the first two ([engine-move](design/engine-move.md)) |
| **A wrong caption reaches users** | the engine still has known unsolved cases (its `docs/ISSUES.md`) | pass its warnings on with every result; the exact build is recorded |
| **Modal suspends an account or changes its terms** | one account already ran out; free use can be restricted ([research](research/modal.md)) | never depend on one account; GPU jobs can fall back to our servers |
| **Cold starts get slow** | snapshots with a GPU are experimental at Modal | the idle wait is a setting; watch start times in the job records |
| **A GPU outage turns into failed requests** | when no Modal account can work, GPU requests fail with a clear error instead of falling back to CPU ([0062](decisions/0062-no-gpu-means-a-clear-failure.md)) | several accounts plug in; alerts when an account pauses; the business backend can resend in CPU mode |
| **Captions late against the video** | a client that separates the audio badly shifts it by up to 161 ms, and we can't see that (F29) | tell client developers how to separate it ([files](design/files.md)) |
| **Storage keeps growing** | nothing is deleted automatically, and videos are large (F30) | watch it; most of it is raw video |
| **A service or the database server goes down** | there is one of each | jobs survive a restart ([orchestration](design/orchestration.md)); look at it again before the social platform |
| **Too much time goes into the services themselves** | more programs to run, update and connect than one | four and no more, on one server, started with one command ([services](design/services.md)) |
| **Translations and paid use** | only 2 of 16 sources are cleared for commercial use (F28) | go through the licences again before charging ([later](later.md)) |
| **The job system's failure handling has bugs** | we write it ourselves instead of using Hatchet or Temporal ([0060](decisions/0060-reusable-job-system.md)) | the pretend worker and kill tests from the first version; copy the proven Postgres layout ([0061](decisions/0061-job-system-storage-and-broker.md)); if bugs keep coming back, a ready-made orchestrator is the way out ([research](research/orchestrators.md)) |
| **The queue database strains under load** | Postgres has known limits as a queue ([research](research/postgres-queues.md)) | the proven layout; nothing else runs on that database; its health is measured; load test M7; a broker per kind when needed |
| **The design turns stiff** | documents tend to become law | each decision says what would change our mind |
