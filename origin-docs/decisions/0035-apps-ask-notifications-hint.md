# 0035. Apps ask for progress; notifications are only a hint

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0042](0042-ask-or-be-told.md) | engineering | 2026-12-21 | likely |

> **Replaced the same day.** Phones and notifications are not this system's concern.

**Situation.** An app has to learn that a result is ready, whether it is open or closed.

**Decision.** An open app asks, and each answer says when to ask again. A notification is sent when the result is ready. The answer to a question always counts.

## Why

* Works on any network, and after the app was closed.
* A lost notification does no harm.
* We can make all apps ask less often when we are busy.

## Other options

* **A permanent connection for live progress:** smoother, but breaks often on phones, and asking would still be needed as a backup.
* **Notifications only:** they are not guaranteed to arrive.

## What it costs us

Progress moves in small jumps, and some questions are wasted.

## Would change our mind

A product that needs live progress, or a second backend that wants to be called: we would add that beside it.

## See also

* [0042](0042-ask-or-be-told.md)
