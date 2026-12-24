# Settings

*Draft.* Every value that can be changed without changing code, in one place. "Owner" values were given by the owner; "proposed" values are starting points to be argued with.

| setting | per | start value | from | used in |
|---|---|---|---|---|
| jobs at a time | CPU server | 2 | owner | [cpu-nodes](../design/cpu-nodes.md) |
| jobs at a time | GPU container | 1 for now | owner, 2026-12-22 ([0058](../decisions/0058-one-job-per-gpu-container.md)) | [gpu-accounts](../design/gpu-accounts.md) |
| idle wait before a container stops | GPU account | 5 s (gone after about 17 s) | owner: minimal; 5 s is today's value | [gpu-accounts](../design/gpu-accounts.md) |
| containers at once | GPU account | 8 | today's value; the Starter plan allows 10 | [gpu-accounts](../design/gpu-accounts.md) |
| credit, and the share of it at which the account stops asking | GPU account | $30, 95 % | the Starter plan's credit; proposed | [gpu-accounts](../design/gpu-accounts.md) |
| CPU to GPU: wait that counts as overwhelmed | system | 5 min | proposed | [cpu-to-gpu-moves](../design/cpu-to-gpu-moves.md) |
| CPU to GPU: audio moved in any 60 min | system | 20 min | owner ("something like") | [cpu-to-gpu-moves](../design/cpu-to-gpu-moves.md) |
| CPU to GPU: moved jobs running at once | GPU account | 1 | proposed | [cpu-to-gpu-moves](../design/cpu-to-gpu-moves.md) |
| CPU to GPU: GPUs always left free | GPU account | 2 | proposed | [cpu-to-gpu-moves](../design/cpu-to-gpu-moves.md) |
| sign of life | running job | every 10 s; lost after 3 missed | proposed | [progress-and-timing](../design/progress-and-timing.md) |
| stuck: no progress mark for | running job | 2 min | proposed; the longest piece of work is about 15 s (F33) | [engine-running](../design/engine-running.md) |
| stop: end the process after | running job | 30 s | proposed | [engine-running](../design/engine-running.md) |
| tries | processing job | 2; a lost machine doesn't count the first time | proposed | [failures](../design/failures.md) |
| tries, and the waits between them | `extract` job | 3; 10 s, then 1 min | proposed | [jobs-service](../design/jobs-service.md#kinds-of-job) |
| time limit | `extract` job | 2 min, plus 1 s per minute of recording | proposed; 0.4 s per minute measured (F31), the rest is for fetching the file | [jobs-service](../design/jobs-service.md#kinds-of-job) |
| jobs at a time | background worker | 4 | proposed | [jobs-service](../design/jobs-service.md#kinds-of-job) |
| minimum accepted processing version | system | 0 | proposed | [results-and-versions](../design/results-and-versions.md) |
| longest recording accepted | system | 60 min | proposed; 58 min is the longest measured (F11) | [intake-and-reuse](../design/intake-and-reuse.md) |
| translation source without a choice | system | `yusuf_ali` | the engine's default | [processing-interface](../design/processing-interface.md) |
| events to a caller are repeated for | caller | 1 day | proposed | [failures](../design/failures.md) |
| alert: oldest waiting job | queue | CPU 15 min, GPU 2 min | proposed | [monitoring](../design/monitoring.md) |
| a link to a file works for | file | 1 hour, 24 hours for uploads | proposed | [access-and-secrets](../design/access-and-secrets.md) |
| requests from one caller | caller | 60 a minute, 5,000 jobs waiting | proposed, only against mistakes | [access-and-secrets](../design/access-and-secrets.md) |
| first progress mark after the start | job | 30 s on CPU, 3 min on GPU (a cold start) | proposed | [jobs-service](../design/jobs-service.md) |
| time limit of one Modal call | job | 5 min, plus about a third of the recording's length | as the engine does today | [jobs-service](../design/jobs-service.md) |
| a mode counts as unavailable after | system | 2 min with no usable worker of that mode | proposed | [queues](../design/queues.md#if-no-worker-of-the-mode-can-work) |
| current engine build | system | – | set at each release | [releases](../design/releases.md) |

The engine's own settings are in [engine-settings](engine-settings.md).
