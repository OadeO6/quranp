# 0008. Extra work goes to a container that is already running

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm on the rule, likely on the details |

**Situation.** An earlier message said "keep GPU containers busy", which sounded like keeping them alive. What was meant was sending more work to a container that is running anyway. The owner agreed with that.

**Decision.** The next GPU job goes to a running container with a free place, if there is one, before a new container is started.

## Why

* It saves a cold start and a second idle wait.
* Nothing is kept alive for it, so it fits decision 0007.

## Other options

* **Leave it all to Modal:** works inside one account, but Modal can't see our other accounts. The scheduler has to do that part.

## What it costs us

The scheduler must follow which accounts have running containers. Two jobs in one container are each slower than alone (F4).

## Would change our mind

Measuring that sharing slows jobs more than a cold start would (M6).

## Later

Since [0057](0057-gpu-workers-on-our-side.md) (2026-12-22): Modal sends a call to a running container of the same account. Across accounts, each GPU worker reports whether its account probably still has one running, and those accounts are tried first.

## See also

* [design/gpu-accounts.md](../design/gpu-accounts.md)
