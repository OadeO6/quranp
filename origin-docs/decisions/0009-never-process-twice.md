# 0009. Audio that was processed before is not processed again

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-14 | firm |

> **Confirmed across users on 2026-12-23** (owner): one user's request may reuse the result made for another user's identical audio, because a result holds no personal data.

**Situation.** The same recitations will be sent many times, and processing is the main cost.

**Decision.** An existing result is reused, whether CPU or GPU made it. Processing again happens only when it is forced.

## Why

* It saves money and answers at once.
* CPU and GPU results are equally accurate (F13), so there is no reason to redo one for the other.

## Other options

* **Keep CPU and GPU results apart:** pays twice for the same quality.

## What it costs us

We must keep results, and need a way to replace old ones after an important fix.

## Would change our mind

Evidence that one mode is clearly better on some kind of recording.

## See also

* [design/intake-and-reuse.md](../design/intake-and-reuse.md)
* [0023. Recognise audio by two hashes](0023-two-hashes.md)
* [0024. Record the exact build, and version the two engine halves separately](0024-build-and-two-versions.md)
