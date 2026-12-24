# 0003. A new repository, and engine work moves there

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-12 | firm |

**Situation.** The engine's repository is a research lab: experiments, large files and many tools beside the code that runs.

**Decision.** The product lives in `~/quranp`. Improvements to the engine are made there too, once it has moved. The old repository keeps the experiments and test material.

## Why

* One home for the engine means no two copies drifting apart.
* A clean start is easier than cleaning around the experiments.

## Other options

* **Clean up the old repository:** keeps one history, but everything stays mixed.
* **Improve in the old one and copy across:** two versions that would soon differ.

## What it costs us

The checking tools have to move as well.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/engine-move.md](../design/engine-move.md)
