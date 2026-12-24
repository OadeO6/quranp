# 0023. Recognise audio by two hashes

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-14 | firm |

**Situation.** Decision 0009 needs a reliable way to say "this is the same audio".

**Decision.** A hash of the file is checked first, then a hash of the extracted audio. Results are stored under the audio hash.

## Why

* The file hash is quick and catches exact repeats.
* The audio hash also catches the same sound in another file.
* Neither can match two different recordings.

## Other options

* **File hash only:** misses the same audio in another file.
* **A fingerprint that tolerates changes:** would catch re-encoded copies, but can match recordings that differ, and the caption times might not fit.

## What it costs us

Re-encoded or trimmed copies are processed again.

## Would change our mind

Real traffic with many near-copies.

## See also

* [design/intake-and-reuse.md](../design/intake-and-reuse.md)
