# GPU accounts (Modal)

Modal runs GPU mode and nothing else ([decision 0005](../decisions/0005-modal-gpu-only.md)). Each Modal account has the same engine deployed and is plugged in as a worker of its own.

## No paying for idle containers

* Nothing is kept warm. With no jobs there are no containers.
* The idle wait, the time a container stays after its last job, is a setting per account and starts at the minimum: 5 s, which means it is gone after about 17 s (F8).
* The next job then starts from the memory snapshot in about 7 s (F6).
* A deploy ends with a few test requests, so the slow first starts (F7) are not felt by users.

## Extra work goes to a container that is already running

* **Within one account,** Modal sends a call to a container that is still running and free.
* **Across accounts,** each GPU worker tells the *jobs* service whether its account had a call in the last few seconds and so probably still has a container up. Those accounts get GPU jobs first ([decision 0008](../decisions/0008-use-running-containers-first.md)). This is a guess: when it is wrong, a job waits about 7 s for a cold start. Accepted for now, and noted [to come back to](../later.md#engineering-choices-to-revisit).

## One GPU worker per account

Each account has a **GPU worker** on our side. It asks for jobs, runs each one as a single Modal call, follows its progress through Modal's queue, and cancels it if it hangs ([jobs-service](jobs-service.md#gpu-workers), [decision 0057](../decisions/0057-gpu-workers-on-our-side.md)). On Modal, a call only receives audio, processes it, and returns the result.

Adding an account means deploying the engine to it, giving its worker a key and starting it. There is no order of accounts to maintain.

The worker also looks after its account:

* **Limits:** how many calls may run at once.
* **Credit:** it counts what each call costs and corrects that daily against Modal's figures. It stops asking for work shortly *before* the credit ends. A spending limit for the whole system comes [later](../later.md).
* **Health:** after repeated failures it asks for no work for a while.

If a worker stops, its running calls still finish on Modal, and it picks them up again when it restarts. Meanwhile new work goes to the other accounts.

## How many accounts?

The system works with one, and more can be added.

| reason for another account | how strong it is |
|---|---|
| **backup** if one is blocked or runs out | strong; it already happened once |
| **credit**: $30 a month each on the Starter plan | real, but Modal can restrict free use and suspend accounts ([research](../research/modal.md)). It must never be what keeps the service alive |
| **more GPUs at once** | weak for a long time: one Starter account allows 10, which is over 300 hours of audio per hour ([scale-and-cost](../context/scale-and-cost.md)) |

## Things to watch

* **The second place in a container is slow to open.** The second engine needs about 30 s after a cold start (F9). For now each container takes one job, so this doesn't arise ([decision 0058](../decisions/0058-one-job-per-gpu-container.md)). Opening it sooner is idea 2 in [engine-speed-ideas](engine-speed-ideas.md).
* **Snapshots with a GPU are experimental** on Modal's side. If they went away, cold starts would be several times longer.
* **Modal may interrupt a container** (F23). The call then fails, and its job is given out again.

Decisions: [0002](../decisions/0002-own-cpu-servers-modal-gpu.md), [0005](../decisions/0005-modal-gpu-only.md), [0007](../decisions/0007-nothing-kept-warm.md), [0008](../decisions/0008-use-running-containers-first.md), [0049](../decisions/0049-workers-plug-in.md), [0057](../decisions/0057-gpu-workers-on-our-side.md).
