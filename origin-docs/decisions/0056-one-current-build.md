# 0056. One current engine build; switching is one setting

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-22 | likely |

**Situation.** With several servers and Modal accounts, a new engine version reaches them at different moments. Today a deploy can be out of date with only a warning.

**Decision.** The *jobs* service knows one current build. Places running another build get no work. A new build is installed everywhere beforehand, and then the setting is switched.

## Why

* A job can't run on old code by accident.
* Going back is the same single step.
* Waiting jobs are never stuck waiting for a particular build.

## Other options

* **Each job names its build when it is created:** jobs waiting during a switch could find no place to run.
* **Several builds at once for normal work:** results would differ depending on chance.

## What it costs us

For a few minutes around a switch, some places stand idle.

## Would change our mind

A need to run two builds for real traffic at the same time, for example for different callers.

## See also

* [design/releases.md](../design/releases.md)
* [0024. Record the exact build, and version processing and translation separately](0024-build-and-two-versions.md)
