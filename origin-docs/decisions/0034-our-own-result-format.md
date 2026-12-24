# 0034. Products get our own result format, not the engine's file

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | firm |

**Situation.** The first draft handed the engine's file to products unchanged. People keep old app versions for months, and the engine will keep changing.

**Decision.** The backend turns the engine's result into a public format with its own version. Within a version, fields may be added but never removed or changed.

## Why

* The engine can change its format without breaking an app in use.
* Internal details stay internal.

## Other options

* **Pass on the engine's file:** nothing to write, but every change in the engine could break an app we can't update.

## What it costs us

One translation step to maintain.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [specs/processing-api.md](../specs/processing-api.md)
* [design/results-and-versions.md](../design/results-and-versions.md)
