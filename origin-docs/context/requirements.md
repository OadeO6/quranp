# Requirements

What the system must do, and where each requirement came from. How it is met is in the design files.

| # | requirement | from | design |
|---|---|---|---|
| R1 | Nothing obviously wrong or misleading reaches a user. Accuracy comes before speed. | owner, standing rule of the engine | [engine-move](../design/engine-move.md) |
| R2 | CPU and GPU work have separate queues. The system does not care whether a user is free or paid. | owner, 2026-12-12 | [queues](../design/queues.md) |
| R3 | Everyone gets results as quickly as possible, in both modes. | owner, 2026-12-12 | [queues](../design/queues.md) |
| R4 | Work is spread over several CPU servers and several Modal accounts. | owner, 2026-12-12 | [cpu-nodes](../design/cpu-nodes.md), [gpu-accounts](../design/gpu-accounts.md) |
| R5 | No money spent on idle containers. The idle wait is configurable and close to the minimum by default. | owner, 2026-12-14 | [gpu-accounts](../design/gpu-accounts.md) |
| R6 | Modal runs GPU mode only. | owner, 2026-12-14 | [gpu-accounts](../design/gpu-accounts.md) |
| R7 | An overwhelmed CPU queue may pass some work to idle GPU capacity, within a limit, without affecting normal GPU jobs. | owner, 2026-12-14 | [cpu-to-gpu-moves](../design/cpu-to-gpu-moves.md) |
| R8 | Every job shows its progress. A stuck job is noticed. | owner, 2026-12-14 | [progress-and-timing](../design/progress-and-timing.md) |
| R9 | We know how long a job spent in each place, including the queue. | owner, 2026-12-14 | [progress-and-timing](../design/progress-and-timing.md) |
| R10 | Audio already processed is not processed again, whichever mode did it, unless forced. | owner, 2026-12-14 | [intake-and-reuse](../design/intake-and-reuse.md) |
| R11 | Every result can be traced to the engine version that made it. | owner, 2026-12-14 | [results-and-versions](../design/results-and-versions.md) |
| R12 | Losing one server or one Modal account slows the system but does not stop it. | engineering, from R4 | [failures](../design/failures.md) |
| R13 | Moving from the MVP to the social platform needs more capacity and different settings, not a redesign. | engineering, from the roadmap | [social-platform-in-mind](social-platform-in-mind.md) |
| R14 | A caller asks for a file to be processed, says CPU or GPU, and gets the result. | owner, 2026-12-21 | [orchestration](../design/orchestration.md), [processing-interface](../design/processing-interface.md) |
| R15 | Both a raw video and a separate audio file can be processed. | owner, 2026-12-21 | [files](../design/files.md) |
| R16 | Stored files are not deleted automatically. | owner, 2026-12-21 | [files](../design/files.md) |
| R17 | Processing is recorded and can be monitored. | owner, 2026-12-21 | [monitoring](../design/monitoring.md) |

**Not yet stated:** target waiting times and expected traffic. Our starting values are in [settings](../specs/settings.md).
