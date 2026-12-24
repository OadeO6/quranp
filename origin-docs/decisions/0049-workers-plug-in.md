# 0049. Every server and every Modal account plugs in the same way

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner (the aim), engineering (the way) | 2026-12-21 | likely |

> **The way was refined twice.** First [0054](0054-containers-ask-for-work.md) let containers ask for work themselves. Then [0057](0057-gpu-workers-on-our-side.md) replaced that: a GPU worker on our side asks for work and runs each job as one Modal call. The aim, every machine plugging in the same way, holds.

**Situation.** Decision 0018 treated CPU servers and Modal differently: servers asked for work, and the scheduler called Modal. The owner: any account should simply be pluggable.

**Decision.** Everything that can run the engine is a *worker* and speaks one protocol: ask for work, check in, report, finish. A Modal account gets a GPU worker on our side that asks on its behalf. There is no fixed order of accounts.

## Why

* Adding an account or a server means giving it a key and starting it.
* The jobs service contains nothing about Modal, so another GPU provider needs only another connector.
* An account in trouble just stops asking, and the others go on.

## Other options

* **Accounts in a list in the scheduler (0018):** every provider's peculiarities end up in the most delicate service.
* **An order of preference between accounts:** more to configure and little to gain. Running containers are filled first, and otherwise any account will do.

## What it costs us

One small connector has to run for each account.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [specs/worker-protocol.md](../specs/worker-protocol.md)
* [design/gpu-accounts.md](../design/gpu-accounts.md)
* [design/cpu-nodes.md](../design/cpu-nodes.md)
* [0018. CPU servers ask for work; GPU jobs are sent](0018-nodes-ask-gpu-is-sent.md)
