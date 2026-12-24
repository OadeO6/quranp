# 0046. There are two pieces of work: processing, and the translation from a source

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** Our design had split a request into eight steps, each repeated on its own after a crash, and the engine into an "expensive half" and a "cheap half". The owner: processing is one thing. Steps are only wanted for showing progress. The only real separation is between processing and making the translation for a source.

**Decision.** Processing is one piece of work that finishes completely or starts again. Making the text for a source is the second piece, and needs only the processing result.

## Why

* It is how the engine already works: everything that uses the audio happens in one run (F15); a translation can be made from the finished result (F14).
* Continuing halfway would add a lot of complication to save seconds on a GPU and a few minutes on a CPU.
* It is much easier to understand.

## Other options

* **Analyse and caption as halves (0022):** needed a change to the engine to separate the caption breaks from the audio, for little gain.
* **Steps that can be resumed:** see above.

## What it costs us

After a crash, the time already spent on that job is lost. Changing the waqf option means processing again.

## Would change our mind

Very long recordings becoming common, where starting again would hurt.

## See also

* [design/orchestration.md](../design/orchestration.md)
* [design/engine-package.md](../design/engine-package.md)
* [0022. Split the engine into an expensive half and a cheap half](0022-analyse-then-caption.md)
