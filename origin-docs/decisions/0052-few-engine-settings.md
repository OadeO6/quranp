# 0052. The engine keeps a handful of settings

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** Today's engine reads 133 environment variables while running. Most are tuned numbers or switches left over from experiments.

**Decision.** A few settings when loading, a few options per call. Tuned numbers become fixed values in the code, switches disappear, and rejected experiments are removed.

## Why

* The engine's own rule already says so: no dead switches.
* A result can be explained by its build alone, because nothing outside can change it unseen.

## Other options

* **Keep them in a settings file:** tidier, but still 133 ways to run an engine that nobody has tested.

## What it costs us

Someone has to go through all 133 and read the history of the switches before removing them.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [specs/engine-settings.md](../specs/engine-settings.md)
* [design/engine-package.md](../design/engine-package.md)
