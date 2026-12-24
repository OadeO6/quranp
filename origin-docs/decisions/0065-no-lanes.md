# 0065. No lanes: fair turns between users are enough

| status | decided by | date | how sure |
|---|---|---|---|
| current; replaces [0019](0019-two-lanes.md) | owner | 2026-12-23 | firm |

**Situation.**

* [0019](0019-two-lanes.md), engineering's idea, gave each processing queue two lanes: one for work someone waits for, and one for work nobody waits for, which ran only when the first was empty. The API had a `background` field for it.
* When the word "background" came to mean the family of ordinary jobs, the lane clashed with it.
* The owner then asked whether lanes are needed at all: "I don't understand where this waiting and bulk comes from, and I'm not sure it is necessary." Asked to decide: "let's drop it."

**Decision.**

* **No lanes.** Within a queue every processing job is equal, and the order is fair turns between turn keys, oldest job first for each key ([0020](0020-take-turns-between-users.md)).
* **The `background` field is gone from the API.**
* **A batch of our own,** for example redoing old results ahead of time after an engine fix, gets a turn key of its own. Like any user, it takes one turn at a time.

## Why

* **Old results are redone when someone next asks for them** ([results-and-versions](../design/results-and-versions.md)), so by default there is no large batch at all.
* **Fair turns already stop a batch from blocking people.** A batch of 5,000 recordings counts as one key: a waiting person's job runs after at most one of the batch's jobs, not after 5,000.
* **Fewer ideas in the design.** The word "background" now means only background jobs.

## Other options

* **Keep two lanes, renamed "waiting" and "bulk":** a guarantee that people always go first, at the price of a concept nobody has needed yet.

## What it costs us

When few people are waiting, a batch gets a large share of the workers, and a person may wait up to one batch job longer: about a minute on CPU, seconds on GPU.

## Would change our mind

Monitoring showing batches noticeably slowing people down, or a business need for bulk work that must never compete with people.

## See also

* [design/queues.md](../design/queues.md)
* [0020. Users take turns](0020-take-turns-between-users.md)
