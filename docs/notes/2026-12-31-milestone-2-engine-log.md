# Milestone 2, the engine track: log

What was done on the branch `milestone-2-engine`, in the worktree `~/quranp-m2-engine`. The brief is the note on scope and checking of the same day, `2026-12-31-milestone-2-scope-cut.md` on `main`; the system track keeps [its own log](2026-12-28-milestone-2-log.md).

## The caption gate

**The harness** (`checks/gate_on_modal.py`, `gate_engine.py`, `differences.py`): old and new engine side by side in one container with an A10G, compared value by value.

* **It can fail.** With the listening window's hop changed from 36 to 35 s in the new engine, the recording longer than one window differed (3 values, 20 to 60 ms) and the two shorter ones didn't. With the same code all three are the same.
* **First runs found three mistakes of its own:** a module of the old repository with the name of one of ours, a module that the core loads only with its first recording, and an exit code that hid the real one.
* **Reviewed by a fresh subagent:** no way for two different results to pass. Six findings, all fixed with a test or tried: results are now kept under the recording's checksum and not only its name; the code is identified before and after it is sent; a part of the engine that failed is noted, because the core goes on without it and says so only among its messages; a budget too small for an alarm is refused; so are token variables that would count for more than the profile; and the types of its test, which failed `just check`.

**The pilot, step 1** (the moved core alone, 35 videos, 34.6 minutes of sound): **35 the same, 364 captions, no difference.** It cost 0.14 dollars.

**The full set** waits for the design session's go: 26.0 hours in the census, which holds the 101 videos and most of the truth sets, and 29.4 hours in truth sets that the census lacks. Its lists are `~/quranp-gate/1-census.txt`, `2-qab.txt` and `3-truth.txt`, links with a name of their own for each recording.

## Part 3: `process`

**Built:** `quran_engine.process` and `quran_engine.marks`, the marks in the core ([0120](../decisions.md#the-engine), [0121](../decisions.md#the-engine)), and a way to run the engine's tests with the models at Modal (`checks/tests_on_modal.py`), on an image like one of our CPU nodes.

**The tests that came with the core** ran for the first time since the move. Three failed, and all three fail the same way on the core as it was before the marks: one missed a tool of the old repository (`verse_audit.py`, now beside it), and two asked for equality to the last bit, or nearly, which depends on the processor (now to rounding).

**Old engine against `process`**, where a recording is first stopped somewhere on its way and then processed again:

| where | recordings | result |
|---|---|---|
| A10G | the pilot, 35 videos; 24 of them stopped first | **35 the same, 364 captions, no difference** |
| A10G | 58 minutes | the same, 678 captions |
| CPU like our nodes | 3 short ones and 18 minutes | the same, 213 captions |
| CPU like our nodes | 58 minutes, 25 minutes of work | the same, 678 captions; 13.6 s at most between two marks; stopped after 11.5 s |

**First review** (a fresh subagent): six findings, all fixed with a test.

1. An error kept every function of the core it came through, with the sound, its posteriors and the models they had in hand, while the next recording ran. It could have left too little room for the third model, and so changed captions.
2. The core was silent for up to 18 s on 18 minutes of sound on a CPU, and longer with the length: the decode is one compiled call ([0122](../decisions.md#the-engine)). The runs had shown it at the same time.
3. No test noticed when the core's state of a recording wasn't cleared.
4. On a GPU the helper threads of a stopped recording went on, and wrote a file into the emptied folder.
5. A FLAC that states a wrong length was called our mistake, or a lack of memory.
6. The caller's own error lost its cause.

**Second review** (another one, of the fixes and of the gate's way through `process`): five, none of which changes a caption, all fixed with a test but the last. The gate didn't notice a part that failed while the engine was loaded; trouble with our own disk was called unusable audio; `KeyboardInterrupt` and its like still held the core's memory; readings ahead went on for a moment after a stop on a GPU; and a container could use, and cost, more than the gate's limit counts, so its processors and memory are now capped.

**Cost of the whole gate so far:** 0.86 dollars, as billed, before the last checks of this part.

## Open

* **Which result to keep when memory is short.** The core leaves out its third model then and says so in a warning. Stored, that weaker result would stand for good. Proposed: fail as out of memory, so that it is tried again. The owner's to decide.
* **The CPU agent** needs `quranp-contracts` and `quranp-worker-kit` of the system track, which aren't committed there yet.
