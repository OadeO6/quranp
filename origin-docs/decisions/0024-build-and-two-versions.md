# 0024. Record the exact build, and version processing and translation separately

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | likely |

**Situation.** Version 0 covers many different states of the engine (0011). Results made before an important fix must be findable.

*Wording since [0046](0046-two-pieces-of-work.md): "the analysis" is the processing result, and "the captions" are the translation.*

**Decision.** Every result records the exact code and models used. The analysis and the captions have their own version numbers.

## Why

* A change of model is visible even when the code is the same.
* A translation fix doesn't throw away expensive analyses.

## Other options

* **One version for everything:** a small caption fix would make every analysis look outdated.
* **Code only:** misses changed models.

## What it costs us

Someone must decide which number a change belongs to.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/results-and-versions.md](../design/results-and-versions.md)
