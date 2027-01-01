# Settings

*Draft.* Every value that can change without changing code, in one place. What is built reads them from `config/backend.yaml` and `config/jobline.yaml`. "Owner" values were given by the owner; "proposed" values are starting points to argue with. The engine's own settings are in [engine](../engine.md#settings).

| setting | per | start value | from | used in |
|---|---|---|---|---|
| jobs at a time | CPU node | 2 | owner | [processor](../processor.md#cpu-nodes) |
| jobs at a time | GPU container | 1 for now | owner, 2026-12-22 | [processor](../processor.md#no-paying-for-idle-containers) |
| idle wait before a container stops | GPU account | 5 s (gone after about 17 s) | owner: minimal | [processor](../processor.md#no-paying-for-idle-containers) |
| containers at once | GPU account | 8 | today's value; Starter allows 10 | [processor](../processor.md#looking-after-an-account) |
| credit, and the share at which the account stops asking | GPU account | $30, 95 % | Starter's credit; proposed | [processor](../processor.md#looking-after-an-account) |
| may take moved jobs | GPU account | yes | proposed | [queues](../queues.md#moving-cpu-jobs-to-the-gpu) |
| CPU to GPU: wait that counts as overwhelmed | system | 5 min | proposed | [queues](../queues.md#moving-cpu-jobs-to-the-gpu) |
| CPU to GPU: the GPU side must be | system | completely idle (nothing waiting or running) | owner, 2026-12-23 | [queues](../queues.md#moving-cpu-jobs-to-the-gpu) |
| CPU to GPU: audio moved in any 60 min | system | 20 min | owner ("something like") | [queues](../queues.md#moving-cpu-jobs-to-the-gpu) |
| CPU to GPU: moved jobs running at once | GPU account | 1 | proposed | [queues](../queues.md#moving-cpu-jobs-to-the-gpu) |
| CPU to GPU: GPUs always left free | GPU account | 2 | proposed | [queues](../queues.md#moving-cpu-jobs-to-the-gpu) |
| a mode counts as unavailable after | system | 2 min with no usable worker of that mode | proposed | [queues](../queues.md#if-no-worker-of-a-mode-can-work) |
| given to a place → started | job | 30 s | proposed | [queues](../queues.md#time-limits) |
| sign of life | worker | every 10 s; lost after 30 s without one | proposed | [queues](../queues.md#time-limits) |
| first progress mark after the start | job | 30 s on CPU, 3 min on GPU | proposed | [queues](../queues.md#time-limits) |
| stuck: no progress mark for | job | 2 min | proposed; the longest piece of work is about 15 s (F33) | [queues](../queues.md#time-limits) |
| stop: end the process after | job | 30 s | proposed | [queues](../queues.md#time-limits) |
| time limit of one Modal call | job | 5 min plus about a third of the recording's length | as the engine does today | [queues](../queues.md#time-limits) |
| tries | processing job | 2; a lost machine doesn't count the first time | proposed | [queues](../queues.md#tries) |
| tries, and the waits between them | `extract` job | 3; 10 s, then 1 min | proposed | [queues](../queues.md#tries) |
| time limit | processing job | 4 h | engineering: only against a job that makes marks for ever; an hour of audio takes about half an hour on a CPU | [queues](../queues.md#time-limits) |
| time limit | `extract` job | 3 min: 2 min plus 1 s per minute of the longest recording accepted | proposed; 0.4 s per minute measured (F31), the rest is fetching. One value for all, because Jobline's limits belong to a kind | [queues](../queues.md#time-limits) |
| jobs at a time | background worker | 4 | proposed | [queues](../queues.md#kinds-of-job) |
| longest recording accepted | system | 60 min | proposed; 58 min is the longest measured (F11) | [requests](../requests.md#extraction-and-identity) |
| minimum accepted processing version | system | 0 | proposed | [engine](../engine.md#versions) |
| current engine build | system | – | set at each release | [processor](../processor.md#releasing-a-new-engine-build) |
| translation source without a choice | system | `yusuf_ali` | the engine's default | [requests](../requests.md#what-a-caller-says) |
| largest file accepted | file | 2 GB | proposed; a 60 min phone video can be large (F30 is for compressed ones) | [requests](../requests.md#uploads) |
| one upload link up to; above it, multipart | file | 100 MB | proposed | [requests](../requests.md#uploads) |
| size of one part of a multipart upload | file | 16 MB | proposed | [requests](../requests.md#uploads) |
| upload through the API up to | file | 100 MB | proposed | [requests](../requests.md#uploads) |
| an upload link works for | file | 24 hours | proposed | [operations](../operations.md#access-and-secrets) |
| an answer is kept for its `Idempotency-Key` for | call | 24 hours, as long as an upload link | engineering (0075) | [api](api.md#asking-twice) |
| the backend isn't ready while a job has waited for Jobline for | system | 1 min | engineering | [operations](../operations.md#monitoring) |
| a link to read a file works for | file | 1 hour | proposed | [operations](../operations.md#access-and-secrets) |
| when to ask again (`poll_after`) | request | 2 s while processing, 10 s while queued, otherwise 1 s | proposed | [api](api.md#state-and-progress) |
| limits per guest | guest | 60 calls a minute, 20 requests waiting, 2 GB uploaded a day | proposed, against abuse and mistakes; not built yet. Waiting: never over 100 ([0105](../decisions.md#the-job-system)) | [requests](../requests.md#who-is-calling) |
| new guest identities | network address | 10 an hour | proposed | [requests](../requests.md#who-is-calling) |
| GPU spending a day, all Modal accounts together | system | $2 (about 200 short jobs at low traffic); resets at midnight UTC | owner's rule (0070); the amount is proposed, change it at will | [queues](../queues.md#the-daily-gpu-spending-limit) |
| nothing heard of a request's job: ask Jobline after | request | every 10 min | engineering; the events repeat by themselves, this is the net behind them | [requests](../requests.md#catching-up) |
| (later) webhooks repeated for | outside client | 1 day | proposed | [api](api.md#being-told-instead-of-asking-later) |
| alert: oldest waiting job | queue | CPU 15 min, GPU 2 min | proposed | [operations](../operations.md#monitoring) |
| switch a kind to the broker at | kind | about 100 jobs a second sustained | engineering; M7 will refine it | [job-system](../job-system.md#a-broker-only-where-a-kind-needs-it) |
