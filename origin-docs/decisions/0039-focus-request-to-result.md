# 0039. For now: everything between a request and its result, and nothing else

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** Engineering's proposal for the backend had gone into plans, free minutes, payments and spending limits. The owner: payments will come, but "we are not planning to build the whole project in one shot".

**Decision.** We design the way from a request to its result: orchestration, processing, progress, records and monitoring. Accounts, plans, payments and spending limits come later. Future use is kept in mind.

## Why

* This part has to be solid before anything can be built on it.
* It can be used and tested without the rest.

## Other options

* **Design the whole backend at once:** spreads attention over things that can't be decided yet.

## What it costs us

Some choices may need adjusting when the business logic is designed.

## Would change our mind

The processing system being solid enough to build on.

## See also

* [later.md](../later.md)
* [context/product-and-scope.md](../context/product-and-scope.md)
