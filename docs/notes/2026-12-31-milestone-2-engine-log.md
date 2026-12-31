# Milestone 2, the engine track: log

What was done on the branch `milestone-2-engine`, in the worktree `~/quranp-m2-engine`. The brief is the note on scope and checking of the same day, `2026-12-31-milestone-2-scope-cut.md` on `main`; the system track keeps [its own log](2026-12-28-milestone-2-log.md).

## The caption gate

**The harness** (`checks/gate_on_modal.py`, `gate_engine.py`, `differences.py`): old and new engine side by side in one container with an A10G, compared value by value.

* **It can fail.** With the listening window's hop changed from 36 to 35 s in the new engine, the recording longer than one window differed (3 values, 20 to 60 ms) and the two shorter ones didn't. With the same code all three are the same.
* **First runs found three mistakes of its own:** a module of the old repository with the name of one of ours, a module that the core loads only with its first recording, and an exit code that hid the real one.
* **Reviewed by a fresh subagent:** no way for two different results to pass. Six findings, all fixed with a test or tried: results are now kept under the recording's checksum and not only its name; the code is identified before and after it is sent; a part of the engine that failed is noted, because the core goes on without it and says so only among its messages; a budget too small for an alarm is refused; so are token variables that would count for more than the profile; and the types of its test, which failed `just check`.

**The pilot, step 1** (the moved core alone, 35 videos, 34.6 minutes of sound): **35 the same, 364 captions, no difference.**

| what | dollars, as billed |
|---|---|
| tries of the harness (4 runs before the pilot, 1 after its review) | 0.10 |
| the pilot | 0.138 |

The full set is 26.0 hours in the census, which holds the 101 videos and most of the truth sets, and 29.4 hours in truth sets that the census lacks.
