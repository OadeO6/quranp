# 0037. Stored files are not deleted automatically

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** Decision 0033 proposed deleting the uploaded file once its audio was extracted. The owner said no.

**Decision.** Files stay in storage until someone explicitly asks for their removal.

## Why

* Old recordings can be processed again with a better engine.
* Files are shared with the rest of the product, so the processing system has no business deleting them.

## Other options

* **Delete after extraction (0033):** cheaper, but rejected.
* **Delete after a number of days:** not wanted now. It can be added as a rule later without changing the design.

## What it costs us

Storage keeps growing, mostly with raw videos (F30).

## Would change our mind

Storage costs becoming noticeable, or a legal duty to delete.

## See also

* [design/files.md](../design/files.md)
* [context/scale-and-cost.md](../context/scale-and-cost.md)
* [0033. Files go straight to storage, and are deleted once the audio is extracted](0033-files-go-straight-to-storage.md)
