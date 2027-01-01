# Milestone 2, the engine track: log

What was done on the branch `milestone-2-engine`, in the worktree `~/quranp-m2-engine`. The brief is the note on scope and checking of the same day, `2026-12-31-milestone-2-scope-cut.md` on `main`; the system track keeps [its own log](2026-12-28-milestone-2-log.md).

## Handover (2027-01-01, 06:45 UTC)

**Where it stands.** The harness, the pilot of the moved core and part 3 (`process`) are done, reviewed and committed; the last code commit is `6ddf35e`, pushed, with all five CI workflows green on it. Nothing is uncommitted. No process of this work runs, here or on Modal, and no container is kept. My throwaway CI branch and worktree are gone.

**The owner has said go for the full set** (told by the design session, 2027-01-01); its own message with the go follows. Nothing of the full set has run.

**Spent:** 0.913 dollars for the whole gate, as billed, all tries included. The full set should cost about 6.40. Never pass 9 in all; 10 is the owner's limit (0101).

### Next 1: the full set, on the moved core, once

* **The code is frozen** in `~/quranp-gate/full-code` (`engine/src` of `6ddf35e`, the version all last checks judged). The old engine is `~/quranp-gate/old`. Don't change either while it runs.
* **The lists** are in `~/quranp-gate/`: `1-census.txt` (729), `2-qab.txt` (31), `3-truth.txt` (533). They name links in `~/quranp-gate/full/`, each with a name of its own, to the recordings, which are read only.
* **Before each run:** `modal profile current` must say `second`, and the billed total is read. The dollars given to a run are the smaller of the figure below and 9 minus what is billed.
* **The runs,** one after the other, each in the background, from this worktree:

```
G=~/quranp-gate; export GATE_NEW=$G/full-code
GATE_CONTAINERS=4 nice modal run checks/gate_on_modal.py --recordings $G/1-census.txt --out $G/runs/full-census --dollars 4.5 > $G/runs/full-census.log 2>&1
GATE_CONTAINERS=2 nice modal run checks/gate_on_modal.py --recordings $G/2-qab.txt --out $G/runs/full-qab --dollars 1.2 > $G/runs/full-qab.log 2>&1
GATE_CONTAINERS=4 nice modal run checks/gate_on_modal.py --recordings $G/3-truth.txt --out $G/runs/full-truth --dollars 3.5 > $G/runs/full-truth.log 2>&1
```

* **A run that stopped goes on** with the same command: recordings with an answer are passed over. That is no second full run. `GATE_THROUGH` and `GATE_DEVICE` stay unset.
* **Billed so far:** the report leaves out the running day unless asked for it, so both are needed and added up, for the app `quranp-caption-gate`: `modal billing report --start 2026-12-31 --json` and `modal billing report --for today --json`.
* **Afterwards:** `modal container list` and `modal app list` show nothing of ours running. The app `quran-engine-fork`, and everything called `projectq`, aren't ours.
* **Every difference is read.** The log's end names them, with whether the old engine differs from itself; each recording's JSON in the out folder has both results, and `old_again`. Both engines refusing a recording alike counts as an error there and is read too. A recording that differs is run again alone. If the code is at fault: fix, and only the affected recordings again. A second full run needs the owner's yes.
* **Then** the result goes into this log and to the design session, with the real cost and whatever was left out. The pilot through `process` is done already, on this version.

### Next 2: the CPU agent (`processor/cpu-agent/`), which can begin while the full set runs

**From the system track it still needs,** none of it committed on `milestone-2` at `14729b3`:

* `contracts/python/quranp-contracts` with `contracts/jobs/process.input`, `process.result` and `processed.schema.json`;
* `libraries/worker-kit` (`Storage`, `Scratch`, `WorkerSettings`, `run`);
* in `config/jobline.yaml` the pools `cpu` and `gpu` and the kind `process`.

They can be read in `~/quranp-m2`, which is never changed from here. When they are committed, `milestone-2` is merged into this branch. Jobline's worker library is here already.

**Can be built before that:** the part that runs an engine in a process of its own. It loads once, takes one recording at a time, passes the marks on, asks for a stop, ends the process when it hasn't stopped within 30 s and starts a new one; it also starts one again that died, for example with `MEMORY_EXIT` (86) from `end_when_out_of_memory`.

**What it must do besides:** a first mark, `fetching`, at once (30 s are allowed); then the engine's marks; then `storing`. The result is stored under `into`, the job's ID and the attempt before it is reported. It adds `made_by` (build from `bundle.build_id`, mode, processor), which `process` doesn't know. Failures: the recording's own fault isn't tried again, a lack of memory and our own trouble are. **A working audio that is gone from storage** needs a reason of its own, because a rerun would meet the same empty place. Its kill test, short and once, belongs to it ("Done when" 6). Then one fresh review, CI on a `ci/b-…` branch, commit, and stop to report.

New decisions are numbered from 0123 on.

### Open

* **The owner's:** when there is too little memory for the third model, the core returns a weaker result with the warning `third_ear_skipped_low_memory`, which would be stored for good. Recommended: fail as out of memory and try again. Until it is decided it stays as it is.
* **After the merge of both tracks:** 3 recordings through the whole system on this server's CPU, each against the old engine here.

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

**Cost of the whole gate with all of this part:** 0.913 dollars, as billed.
