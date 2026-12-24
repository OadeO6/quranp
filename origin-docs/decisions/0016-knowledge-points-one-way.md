# 0016. Each part knows only about the parts below it

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | firm |

**Situation.** Today's engine decides where it runs, connects to servers over ssh and calls Modal.

**Decision.** The business logic knows users. The processing system knows jobs and machines. A machine knows engine processes. The engine knows audio.

## Why

* Each part can be tested and replaced alone.
* A new kind of machine or a new plan changes one part.

## Other options

* **Keep the routing in the engine:** works for one server and one account, and doesn't grow.

## What it costs us

A little more code at the borders.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/services.md](../design/services.md)
