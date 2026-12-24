# 0006. An overwhelmed CPU queue may pass a little work to idle GPUs

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm on the rule, likely on the details |

**Situation.** If many jobs wait for the CPU servers while the GPU side is idle, people wait for no good reason. Moving jobs freely would spend credit and could slow GPU jobs.

**Decision.** Jobs may move only when the CPU queue is overwhelmed and the GPU side is idle. They become GPU jobs, must never affect normal GPU jobs, and are limited to about 20 minutes of audio an hour.

## Why

* It shortens long waits at a small, known cost.
* The limit makes a surprise bill impossible.

## Other options

* **Never move:** simplest, but people wait beside idle capacity.
* **Move whenever the GPU is free, without a limit:** spends credit without control.
* **An allowance that refills steadily:** could let nearly 40 minutes through in one hour, so we count the last 60 minutes instead.

## What it costs us

One more mechanism to build, and a few cents an hour when it is used fully.

## Would change our mind

The limit is used up every day: then we need more CPU servers. Or GPU traffic becomes steady, so "idle" never happens.

## See also

* [design/cpu-to-gpu-moves.md](../design/cpu-to-gpu-moves.md)
* [0021. Moved jobs run in their own containers](0021-moved-jobs-run-apart.md)
