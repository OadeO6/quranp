# Milestone 2, the engine track: log

What was done on the branch `milestone-2-engine`, in the worktree `~/quranp-m2-engine`. The brief is the note on scope and checking of the same day, `2026-12-31-milestone-2-scope-cut.md` on `main`; the system track keeps [its own log](2026-12-28-milestone-2-log.md).

## Where it stands (2027-01-01, evening)

* **The caption gate has passed:** the full set ran once on the moved core, 1,293 recordings, nothing left out: 1,292 the same, and one whose word times also change from one hearing to the next in the old engine alone ([the result](#the-caption-gate)). The gate has cost 8.92 dollars in all. Nothing of it runs any more, and no container is kept.
* **Too little memory for a model** ends in `OutOfMemoryError`, which is tried again, and never in a weaker result ([0123](../decisions.md#the-engine), the owner's rule).
* **The CPU agent is done** ([part 4](#part-4-the-cpu-agent)).
* **`milestone-2` is merged into this branch** up to `e0b982a`. What is left needs both tracks: 3 recordings through the whole system on this server's CPU, each against the old engine here ("Done when" 1).
* **No process of this work runs,** here or on Modal. Outside the repository lies `~/quranp-gate` (code, lists, results and logs of the gate), which can go when milestone 2 is accepted.

## The caption gate

**The harness** (`checks/gate_on_modal.py`, `gate_engine.py`, `differences.py`): old and new engine side by side in one container with an A10G, compared value by value.

* **It can fail.** With the listening window's hop changed from 36 to 35 s in the new engine, the recording longer than one window differed (3 values, 20 to 60 ms) and the two shorter ones didn't. With the same code all three are the same.
* **First runs found three mistakes of its own:** a module of the old repository with the name of one of ours, a module that the core loads only with its first recording, and an exit code that hid the real one.
* **Reviewed by a fresh subagent:** no way for two different results to pass. Six findings, all fixed with a test or tried: results are now kept under the recording's checksum and not only its name; the code is identified before and after it is sent; a part of the engine that failed is noted, because the core goes on without it and says so only among its messages; a budget too small for an alarm is refused; so are token variables that would count for more than the profile; and the types of its test, which failed `just check`.

**The pilot, step 1** (the moved core alone, 35 videos, 34.6 minutes of sound): **35 the same, 364 captions, no difference.** It cost 0.14 dollars.

**The full set** ran once on 2027-01-01, with the owner's go: the moved core as of `6ddf35e` beside the old engine, on an A10G, both hearing each recording at the same time.

| set | recordings | hours | the same | captions |
|---|---|---|---|---|
| census, with the 101 videos and most truth sets | 729 | 26.0 | 728 | 15,667 |
| QAB cases | 31 | 6.8 | 31 | 4,930 |
| the other truth sets | 533 | 23.6 | 533 | 14,057 |
| **all** | **1,293** | **56.4** | **1,292** | **34,654** |

* **The one that differs,** `dev/s_ghamadi_065__reverb_mid` (a recitation with artificial echo, 162 s), differs from itself. It was heard again in a run of its own. In all, the old engine gave two versions in four hearings and the new one two in two; one version is common to both. The captions, their words and the verses are always the same. What moves is the time of a few words inside two captions, by 100 ms at most, and the start of one caption by 10 ms. The new engine's second version moves words that the old one's four hearings didn't move, by as much as the old one moves others. It can't be told apart from the GPU's own variation, and nothing points to the move.
* **No engine refused a recording,** and no part of an engine failed in silence. In 41 recordings neither finds a caption.
* **Four recordings of 61 to 93 minutes** had to go into the image: Modal has a container fetch large arguments from the internet, which ours can't reach. Until that was found, one of them had cost 0.36 dollars for nothing.

**What it all cost,** as billed by Modal: **8.92 dollars** for everything since the first try, of the 10 allowed. The full set took 7.88 of that, and 6.40 were expected: an hour of sound cost 0.13 dollars and in the QAB set 0.17, not 0.11 as in the pilot, and there was the recording that couldn't be fetched. The rest are the pilots, the runs on a CPU and the tests with the models.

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

**After the owner's rule on memory** ([0123](../decisions.md#the-engine)): all 49 tests with the models on Modal, 4 recordings through the gate, the same. One fresh review: three findings, fixed. Real errors of two libraries weren't recognised as a lack of memory, a test could pass for another reason, and most marks of a failure had no test.

## Part 4: the CPU agent

**Built:** `processor/cpu-agent/` ([processor](../processor.md#cpu-nodes), [0124](../decisions.md#the-processor)): the agent on Jobline's worker library and the worker kit, with the engines in processes of their own; its image, its key for storage, a place in the local setup (`dev/bundle.yml`), and a CI workflow. Jobline's worker library got a step before the first job, `prepare`.

**With the real engine,** on a CPU at Modal like one of our nodes, before the agent was connected: two engines at once gave the same captions as in the gate; a stop took 1.3 s and kept the process; one that was killed in the middle failed its recording alone and was ready again after 63 s. The first start, which compiles a model, took 169 s.

**The kill test** (`tests/test_killing_processing.py`): agents and engines are killed while real jobs run through the real Jobline and storage; only the engine pretends. It found what reading hadn't: an engine that was killed while it *loaded* made its agent give up, and with it the other engine's job. It now may fail three times in a row.

**Reviewed by a fresh subagent:** six findings, none of which lost or spoiled a result, all fixed with a test.

1. A hung engine was ended 25 s after the agent heard of the stop, but it can hear of it 10 s late, and Jobline waits for 30 in all. Now 15.
2. With a wrong storage key an agent would have failed every waiting job within seconds. It now ends itself.
3. It said hello only after loading, which can take longer than the two minutes after which waiting requests fail with `cpu_unavailable`.
4. After a crash the next job could be given to the engine that was still loading, although the other one was ready.
5. An engine that couldn't start went unnoticed if its job was stopped in the same moment, and the next job would have waited for 15 minutes.
6. Some guarantees had no test that could fail, such as that two jobs never share an engine.

**Not checked yet:** the agent as a whole with the real engine and real storage. That is the run on this server after the merge.
