# 0002. CPU jobs on our own servers, GPU jobs on Modal, several of each

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-12 | firm |

**Situation.** The engine runs on both CPU and GPU. We have CPU servers and use Modal for GPUs.

**Decision.** CPU work runs on our own servers and GPU work on Modal. Both sides can have several members ("nodes"), and work is spread over them.

## Why

* Our servers are already paid for and need no start-up time.
* Modal is paid only while it works, which suits a GPU with little traffic.
* Several of each means one failure doesn't stop us, and we can grow by adding more.

## Other options

* **Modal for everything:** nothing to manage, but it spends credit on every job and depends on one provider.
* **Own servers for everything:** no GPU speed, or a GPU paid for all day.

## What it costs us

Two kinds of machines to run and keep on the same engine version.

## Would change our mind

Steady GPU traffic high enough that a rented GPU server is cheaper than Modal; or a busy period showing our own CPU servers cost more than GPU per hour of audio (they are about equal today).

## See also

* [design/cpu-nodes.md](../design/cpu-nodes.md)
* [design/gpu-accounts.md](../design/gpu-accounts.md)
* [context/scale-and-cost.md](../context/scale-and-cost.md)
