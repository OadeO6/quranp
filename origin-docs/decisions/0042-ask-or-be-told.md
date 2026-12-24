# 0042. A caller can ask for progress, and is also told about changes

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** Decision 0035 was about phones and notifications. That is the business backend's and the front end's concern. The caller here is usually another program.

**Decision.** A caller can ask for the state at any time. It is also sent an event at each change of state, repeated until it is received.

## Why

* Asking always works, even after a long interruption.
* Events save asking again and again.

## Other options

* **Asking only:** simplest, but slow to notice or wasteful.
* **Events only:** a caller that was down would have to guess.

## What it costs us

Events can arrive twice or late, and callers must cope with that.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/processing-interface.md](../design/processing-interface.md)
