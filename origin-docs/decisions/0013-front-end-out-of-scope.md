# 0013. The front end is not our concern; we return the result

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** An earlier draft suggested that the phone should burn captions into the video and upload only the audio.

**Decision.** Front end and backend are separate responsibilities. Burning captions into a video belongs to the front end. This project provides the result and doesn't decide what a front end sends or does.

## Why

* Each side can change without the other.
* The backend stays useful to more than one product.

## Other options

* **Design the upload around the mobile app:** withdrawn. Intake accepts audio or video instead.

## What it costs us

We may receive whole videos when the audio would have been enough.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [context/product-and-scope.md](../context/product-and-scope.md)
* [design/intake-and-reuse.md](../design/intake-and-reuse.md)
