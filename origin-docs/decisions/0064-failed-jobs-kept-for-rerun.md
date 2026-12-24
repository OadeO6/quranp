# 0064. Every failed job is kept in one list and can be run again

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner (the need), engineering (how) | 2026-12-23 | firm on the need, likely on the details |

> **Refined in round 3 (owner):** reruns go through **API endpoints**, not only a person's tool: the caller can list failed requests, and rerun one or all of them. Roles and permissions come later; for now the only caller is our own backend, with its key. A failed request has no result. It is kept as a failed request until it is rerun, and then it goes through processing again with the usual events.
>
> **Round 5 (owner):** a rerun uses the request's own mode, unless the rerun call names another. The mode stays the caller's choice.

**Situation.** With [0062](0062-no-gpu-means-a-clear-failure.md) widened to both modes, a request fails with a clear error when no worker of its mode can work. The owner agreed, and added: "we should have a place to record all the failed processing so we can potentially rerun them later."

**Decision.**

* **Nothing that failed is thrown away.** A failed job stays in the job system with its kind, its input, its reason, its attempts and when it failed. That makes **one list of failed jobs**, which can be filtered by kind, reason, mode and time.
* **Rerun, when the caller asks through the API:** a failed request (and its job) can be run again, one, many by filter, or all. For example, "every `gpu_unavailable` failure from last night". Its tries start again. Who reran it, and when, is recorded.
* **No automatic reruns for now.** A failure caused by the file itself (`not_audio`, `too_long`) simply fails again, cheaply. The caller decides which failures are worth another try.
* **It belongs to the job system,** so it works for every kind: processing, extraction, e-mail. quranp mostly uses it for processing. This is the usual "dead-letter list plus retry" of established job systems.

## Why

* **Outages now end in failures by design** (0062). Those requests should be easy to recover once the outage is over, without anyone resending files.
* **Engine failures** (`stuck`, `internal_error`) are worth running again after a fix.
* **It costs almost nothing:** the job system keeps failed jobs anyway. The list is a view, and rerun is one operation.

## Other options

* **Automatic reruns after an outage:** convenient, but they might run work nobody wants any more, at a cost on GPU. They can come later as an option.
* **The caller sends the request again:** it still can, but then every caller has to remember and resend. The list keeps it in one place.

## What it costs us

Failed jobs are stored for good. They are small.

## Would change our mind

Reruns becoming routine for a reason that could be automated safely, such as "every `gpu_unavailable` failure once a GPU account is back".

## See also

* [design/job-system.md](../design/job-system.md#failed-jobs-and-reruns)
* [0062. When no worker of the chosen mode can work, the request fails with a clear error](0062-no-gpu-means-a-clear-failure.md)
