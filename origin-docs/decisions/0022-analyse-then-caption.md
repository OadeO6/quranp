# 0022. Split the engine into an expensive half and a cheap half

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0046](0046-two-pieces-of-work.md) | engineering | 2026-12-14, corrected 2026-12-21 | likely |

> **Replaced on 2026-12-21.** The owner's cut, between processing and translation, is simpler and is where the engine already separates.

**Situation.** Listening to the audio is nearly all of the cost. Translation and caption style come after it.

**Decision.** *Analyse* uses the audio and its result is stored. *Caption* chooses breaks and adds a translation without the audio.

## Why

* Another language or style costs almost nothing.
* Improvements to captions reach old results without listening again.

## Other options

* **One step, as today:** any change of option other than the translation means a full run.
* **Prepare every option in advance:** simple for waqf (on or off), wasteful for translations.

## What it costs us

It needs a real change. The first draft said the split already existed, which was wrong: choosing the breaks still reads the audio (F15).

## Would change our mind

The stored analysis turning out too large, or caption improvements usually needing the audio after all.

## See also

* [0046](0046-two-pieces-of-work.md)
