# The engine

An installable Python package. It knows nothing about queues, servers, Modal, storage or callers ([processor](processor.md) runs it). The working engine is in `~/quran_exp/engine1-fork`; its own docs (`AGENTS.md`, `docs/VERIFY.md`, `docs/ISSUES.md`) remain the reference for how it was tuned and checked.

## Two calls

| call | in → out | used by |
|---|---|---|
| **process** | working audio + options → recited words, caption breaks, times, flags | processor workers |
| **translate** | a processing result + a source → the text of each caption | the *translations* module |

**Today's code already works this way:** everything that needs the audio happens in one run (F15), and another translation is made from the finished result alone (F14). The move doesn't have to invent this split.

* `translate` works without the speech models and their large libraries (F26), so *translations* installs a light version of the package.
* **Waqf** changes where captions break (F16), so it belongs to `process`: a result with waqf and one without are two results. It is off by default. If it is used often, both could be made in one run, since choosing breaks takes about 0.4 s per minute of audio (F31).

```python
engine = Engine.load(bundle, work, settings)          # once per process; a minute or more
done   = engine.process(audio, options, on_progress=tell, cancel=asked_to_stop)
text   = Translator(bundle).translate(done.recitation.captions, "yusuf_ali")   # no models needed
```

* Everything it needs is passed in; everything it makes is returned. An engine gets **one work folder when it is loaded**, for itself alone, and empties it after every recording, also after one that failed or was stopped.
* **An engine takes one recording at a time**, because the core keeps what it knows of a recording in its modules. Two at a time are two processes.
* **Failures come back as clear kinds:** unusable audio, too long for the memory this engine may ever use, out of memory just now, cancelled, internal error. What the caller's own functions raise comes back unchanged.
* **A model without room is an error, never a weaker result.** The core would go on without its third model, which needs 3 GB for a while, and what it finds then would be kept for good. `process` stops it with "out of memory just now", and so it does for a lack of memory in any other model; the recording is tried again. An engine on a CPU doesn't even start where there are less than 10 GB, because there the third model would never have room ([0123](decisions.md#the-engine)).
* **What a stopped recording leaves behind is dropped.** The core allows its third model a certain time for each recording and forgets it only when the recording is finished: without this, one that was stopped and started again could get other captions.
* What `process` returns is in [contracts/result](contracts/result.md), but for `made_by`: the build, the mode and the processor are known to the worker, which adds them.
* **An error holds nothing of the recording.** Python's errors keep every function they came through, with all it had in hand; `process` empties these before it raises, or what an error holds could leave the next recording too little room for the third model.

## The light parts, and the bundle

`quran_engine.audio` and `quran_engine.translate` are what the backend installs. They need no speech models and load no large library.

* **`audio`** makes the working audio of a file, 16 kHz mono FLAC, and its audio hash. **Which ffmpeg decodes a file can change its samples**, so exactly one version is accepted, 6.1.1, and the extractor's own version is part of the hash. It refuses what isn't audio or is too long, and containers that name other files (a playlist called `.mp4` would make ffmpeg read them). A recording that is too long is refused before the work only if its file states its length: MP4 and its family with a length in the index, WAV, FLAC, AIFF, CAF, W64 and MP3. For the others the length would be guessed from time stamps, so they are decoded first. **A failure is never taken for an answer.** The core would go on when a look at the file fails, and could make silence of a good recording; so it only gets to see programs that did their work. And the result is looked at too: if it is quiet, the channels are mixed the other way as well, and if that is many times louder, they had cancelled each other, and it is taken. If a program couldn't do its work for a reason that lies with us (killed, not started, no answer, no thread or room left, couldn't read on), the extraction may be tried again; if the file made it fail, or kept it busy for longer than it may compute, the file is refused.
* **The samples also depend a little on the processor:** ffmpeg calculates with FMA where the processor has it, as every x86 server of the last ten years does, and slightly differently without it (173 of 320,250 samples in one AAC recording). The same sound extracted on both kinds gets two audio hashes and is processed twice; a wrong match is impossible. So the extract workers all run on x86 with AVX2 and FMA; an ARM machine would be a change of the extractor.
* **`translate`** lists the sources with their status and credit line and makes the text of one for the captions of a result. One call at a time; a source is loaded when it is first used.

**The bundle** is the folder with the models and texts, 113 files and 4.4 GB, of which `translate` needs 86. It isn't in the repository: `quran_engine/bundle/manifest.json` names every file with its size and checksum, and is. A program checks its folder against the manifest when it starts (a file too many counts too, because the core uses some texts whenever they are there), and `just check-engine-whole` reads every byte of it. Our server is too loaded for that, so `checks/tests_on_modal.py` runs the same tests on Modal, in an image like one of our CPU nodes. For now the bundle lies on our development machine; where it is kept for servers comes with releases ([processor](processor.md#releasing-a-new-engine-build)).

**One file in it was a hidden download:** the Whisper model came without its `tokenizer.json`, so the library fetched openai/whisper-tiny's from the internet, or from a cache that happened to be there. Our checks run the engine offline, so a missing file shows.

## What we leave behind from the experiment

| today | the trouble it causes | instead |
|---|---|---|
| 133 environment variables, some changed for each job (F19) | hidden effects; one job per process | a handful of settings at load, options with each call ([below](#settings)) |
| per-job state in module globals (F12) | one job per process; state can leak into the next job | state belongs to the call |
| the engine picks the machine, uses ssh, calls Modal | can't be changed or tested alone | the job system and the workers do that |
| caches written inside the engine's own folder | jobs share files on disk | a scratch folder per job |
| results and errors written as files, exit codes read by the caller | the caller has to guess what happened | returned values and clear errors |
| says nothing until it is finished | no progress; a hung job looks like a slow one | progress marks while running |
| research and product files in one folder, loaded by path tricks | nobody can tell what ships; a copy once loaded the wrong code | a normal package with only what runs |
| preview video inside the pipeline | not our job | removed |

## Progress marks

Measured on four recordings of 30–90 s on a CPU server (F32):

| part | share of the time | can it count its own progress? |
|---|---|---|
| **listening** (the main model reads the audio) | 49–62 % | yes: windows of 40 s, done out of total |
| **repairing**, the two longest passes | 13–35 % | yes: stretches of sound, one by one |
| everything else | 14–26 % | no, but each piece takes a few seconds at most |

The core makes a **mark** whenever it completes something countable: a window, a stretch of sound, a pass (`quran_engine.marks`). One rule serves three needs:

| need | how marks serve it |
|---|---|
| **progress** | marks give the position; between them the shown progress moves on with the expected time, never past the next mark |
| **stopping** | at every mark the engine checks whether it should stop |
| **stuck** | no mark for 2 min means it hangs ([queues](queues.md#lost-stuck-and-finished-but-not-reported)) |

* **A mark at least every 15 s or so.** On a CPU one listening window takes 13–15 s, the longest single piece (F33); on a GPU, a quarter of a second.
* **Progress never goes backwards.** When much sound stays unexplained, the engine decodes and repairs a second time (F36), which can't be known in advance: progress then slows instead of jumping back. For the same reason "repair pass 12 of 30" is never shown. Each finished piece takes the progress a little closer to the end of the stretch the core is in, and only the next stretch goes beyond it.
* **The decode goes over the whole recording in one compiled call**, which can't make marks itself and grows with the length: 18 s for 18 minutes of sound on a CPU. It runs beside the thread that makes the marks, writes down which moment it is at, and is told there to stop (`marks.beside`). If it doesn't get on, there are no marks, so a hang still shows.
* **The caller hears a mark every two seconds at most.** The core makes far more; at each of them it only asks whether to stop.
* **A stop goes through the core as something it can't catch.** The core catches every ordinary error, skips the pass that raised it and goes on, so a stop raised as one would give a result with other captions. The same holds for whatever the caller's function raises when it is told a mark.
* **Each part has a share of the total**, learned from past jobs, different on CPU and GPU.
* **Each machine times its own steps** and sends durations, never clock times: clocks of different machines differ. Waiting and starting are timed by the job system.

**Stopping:** the worker asks; at its next mark the engine stops and is ready for another job at once, models still loaded (up to about 15 s on a CPU). If nothing happens for 30 s, the worker ends the process and starts a new one, which loads the models again.

## Sharing the models

All models are used through a few narrow functions: read the audio with the main, second or third model; write down what Whisper hears; compare how well texts fit a sound. We make that border official: **one small interface, the "ears", in front of all models**. It then no longer matters to the rest of the engine whether the models live in the same process or another.

* **On a CPU there is little left to gain:** the operating system already keeps the largest model once for all processes (two processes used 3.2 GB instead of 4.6 GB, F34).
* **On a GPU it matters:** each process holds about 5 GB of GPU memory (F10), and a second one needs about 30 s after a cold start (F9). Two jobs in one process is the simpler way and is tried first (M2); one model process serving light ones is the other. Neither is needed while each GPU container takes one job.

## Settings

Today's 133 environment variables become a handful ([the full sorted list](#the-complete-list)). `process` has them outside already: it takes the options and settings below, removes every other switch of the core from its environment, and sets the core's own from them. Inside the core the variables are still there; they go with its inner cleanup.

| group | how many | what becomes of them |
|---|---|---|
| choices for one job | 3 | options of the call |
| about the machine | 20 | six settings, given at load |
| tuned numbers | 53 | fixed values in the code, beside what they control |
| switches that are always on | 27 | the switch goes, the behaviour stays |
| switches that are off | 12 | the switch and its code go, after checking each one |
| where to run, servers, Modal, console | 15 | not the engine's business: the workers', or gone |
| looking for faults | 3 | one option: "keep a detailed record of this run" |

**Options with each call:**

| option | values |
|---|---|
| `process`: `waqf` | off (default), on |
| `process`: `trace` (comes with the core's inner cleanup) | off (default), on |
| `translate`: `source` | one of the sources |
| `translate`: `allow_unverified` | off (default); on is needed for sources marked "unavailable" |

**Settings at load:**

| setting | values |
|---|---|
| `device` | `cpu` or `gpu`. It sets the number format of every model together, so untested mixtures can't happen |
| `threads` | default: one per physical core, for every engine process, so a job running alone has the whole machine |
| `third_model` | always on. Off to save memory isn't offered, because it changes captions ([0123](decisions.md#the-engine)) |
| `memory_limit` | default: what the machine has. On a CPU at least 10 GB |
| `precompile` | on (default) or off, for a single run. Only a CPU uses it. It needs a C++ compiler, the program `openssl` and Python's headers. What is compiled is kept in the work folder for the next start, if the start got to its end; otherwise the next one begins anew. If compiling fails, the model works as it is, more slowly, and the log says so. After the start nothing is compiled any more: sounds of about a second and less, which the compiled model isn't for, go through the model as it is |

**Why the tuned numbers become fixed:** they were found together, by testing on hundreds of recordings. Changing one from outside gives an engine nobody has checked, and the build wouldn't show it. To try another value, change the code: that makes a new build, compared with the old one like any other.

### The complete list

Listed from the code on 2026-12-21, engine commit `6948987`. **A first pass:** a script sorted it by default values, with only the machine, job and server groups picked by hand. Some tuned numbers belong to switched-off code and should go with it (for example `QURAN_ROBUST_SIGMA`, `QURAN_QENGINE`). Before anything is removed, its history in the engine's `docs/ISSUES.md` is read.

**Choices for one job:** `QURAN_FORCE_UNVERIFIED`, `QURAN_TRANSLATION`, `QURAN_WAQF`

**About the machine:** `MKL_ENABLE_INSTRUCTIONS`, `QURAN_CTC_ACCEL`, `QURAN_CTC_DEVICE`, `QURAN_DEVICE`, `QURAN_EAR2_DEVICE`, `QURAN_EAR2_PARALLEL`, `QURAN_EAR3`, `QURAN_EAR3_DEVICE`, `QURAN_FFMPEG`, `QURAN_LL_DEVICE`, `QURAN_MEM_GUARD`, `QURAN_MEM_LIMIT_GB`, `QURAN_MEM_WATCHDOG`, `QURAN_THREADS`, `QURAN_WARMUP_SEC`, `QURAN_WHISPER_CACHE`, `QURAN_WHISPER_COMPUTE`, `QURAN_WHISPER_DEVICE`, `TORCHINDUCTOR_CACHE_DIR`, `TORCHINDUCTOR_COMPILE_THREADS`

**Tuned numbers**, with today's value: `QURAN_ALT_MARGIN` 1.0, `QURAN_CTC_HOP` 36, `QURAN_CTC_TRIM` 2, `QURAN_CTC_WIN` 40, `QURAN_DUP_GAP` 0.45, `QURAN_E4_G` 4.0, `QURAN_E4_MAX` 10, `QURAN_EN_BLOCK_MARGIN` 3.0, `QURAN_EN_EDGE_MARGIN` 0.4, `QURAN_EN_EDGE_MARGIN_LEFT` 0.5, `QURAN_EN_EDGE_ORPHAN_HARD` aux, `QURAN_EN_EDGE_ORPHAN_LEFT` auto, `QURAN_EN_EDGE_PIVOT` 0.5, `QURAN_EN_EDGE_SUPPORT` 0.0, `QURAN_EN_NONEMPTY` 0.15, `QURAN_HEAD_FRAC` 0.7, `QURAN_HEAD_LET` 2.5, `QURAN_HEAD_MAX` 3.0, `QURAN_HEAD_MIN` 0.2, `QURAN_HOMOPHONE_CAP` 8, `QURAN_LEN_PRIOR` raw, `QURAN_M_MARGIN` 0.5, `QURAN_NEURAL_LAYER` 8, `QURAN_NEURAL_MODEL` xlm-roberta-base, `QURAN_NEURAL_TAU` 0.07, `QURAN_NEURAL_W` 1.0, `QURAN_NOM_K` 4, `QURAN_NOM_REL` 0.6, `QURAN_NOM_ZTIE` 0.3, `QURAN_PAUSE_TAU` 0,0,0.5, `QURAN_PIVOTS` TRN.DEFAULT, `QURAN_PIVOT_DF` 1.0, `QURAN_PIVOT_RATE` 4.0, `QURAN_PIVOT_W` 1.0, `QURAN_PIVOT_WF` (defaults to `QURAN_PIVOT_W`), `QURAN_QENGINE` onednn, `QURAN_ROBUST_SIGMA` 0.01, `QURAN_SEG_MODE` 4, `QURAN_TAIL_AFTER_DIP` 1.0, `QURAN_TAIL_BRIDGE` 0.6, `QURAN_TAIL_LET` 2.5, `QURAN_TAIL_MAX` 10, `QURAN_TAIL_PER` 0.8, `QURAN_TAIL_REL` 15, `QURAN_TAIL_RUN` 0.25, `QURAN_TAIL_START` 0.3, `QURAN_W_SCORE` -5.0, `QURAN_W_ZHI` 3.0, `V2_CAP_BASE` 1.0, `V2_CAP_FLOOR` 2.5, `V2_CAP_PER` 0.3, `V2_PAUSE_MIN` 0.45, `V2_PAUSE_SHRINK` 10

**Always on:** `QURAN_CHUNKS`, `QURAN_EDGE`, `QURAN_EDGE_E4`, `QURAN_EN_BLOCKS`, `QURAN_EN_BRACKET`, `QURAN_EN_BRACKET_MODE`, `QURAN_EN_EDGE`, `QURAN_EN_EDGE_HARD`, `QURAN_EN_EDGE_ORPHAN`, `QURAN_EN_NOBREAK`, `QURAN_EN_REBALANCE`, `QURAN_EN_UNION`, `QURAN_HEAD`, `QURAN_NEURAL`, `QURAN_PASS_F`, `QURAN_PASS_G`, `QURAN_PASS_M`, `QURAN_PASS_Q`, `QURAN_PASS_T`, `QURAN_PASS_X`, `QURAN_TAIL`, `QURAN_TIGHT`, `QURAN_VERSE_BREAK`, `QURAN_WSCORE_BATCH`, `QURAN_W_LEAD`, `QURAN_W_ONSET`, `VF_ADAPTIVE`

**Off:** `QURAN_ATOMS`, `QURAN_ATOM_MATCH`, `QURAN_CTC_QUANT`, `QURAN_EN_EDGE_DEFAULT`, `QURAN_EXTRACT`, `QURAN_NEURAL_DEFAULT`, `QURAN_NEURAL_ONLY`, `QURAN_PIVOT`, `QURAN_PROFILE`, `QURAN_ROBUST_K`, `QURAN_SEG_EPS`, `QURAN_STRICT_EXTRACT`

**Not the engine's business:** `HF_TOKEN`, `MODAL_PROFILE`, `QURAN_BACKEND`, `QURAN_CONCURRENCY`, `QURAN_MODAL_ACCOUNTS`, `QURAN_MODAL_PYTHON`, `QURAN_MODAL_SETTINGS`, `QURAN_MODAL_TIMEOUT`, `QURAN_REMOTE_START_TIMEOUT`, `QURAN_REMOTE_TIMEOUT`, `QURAN_SLOT_PARAMS`, `QURAN_SSH`, `QURAN_STAGE_DIR`, `QURAN_STAGE_INPUT`, `QURAN_WORKER_CHILD`

**Looking for faults:** `QURAN_EDGE_DEBUG`, `QURAN_TRACE`, `QURAN_W_LEAD_LOG`

## Versions

The engine stays at **version 0** until the official launch. "0" alone can't tell two results apart, so every result also carries:

* **build:** the exact code and the exact models and data. A changed model with the same code is a different build.
* **processing version** and **translation version**, separately. A fix in a translation then means making the texts again, which is cheap, not processing everything again.
* **where it ran:** mode, machine, type of processor, and whether it was moved from CPU to GPU.

A stored result never changes: a new version is a new item, so it can be handed out any number of times without checking whether it is current.

**Reaching old results after a fix:** there is a **minimum accepted processing version** (0 to start). Raising it means older results no longer count, so that audio is processed again when next asked for, or earlier as a batch of our own with its own turn key. It costs money in proportion to what is stored, so it is for mistakes users should not keep seeing, not for every release.

## How the engine moves

"Don't copy the poor design" and "don't lose the accuracy" pull in opposite directions. The poor design is mostly in the **shell** (settings, global state, files, machine choice). The value is in the **core**: the Quran-aware decoding and about 30 repair passes, tuned over 30 rounds of testing. We rebuild the shell and carry the core over carefully.

| step | what changes | accepted when |
|---|---|---|
| 1. **Move** | the modules that really run (55 of about 240, F19) go into a proper package; same logic | captions identical |
| 2. **Rebuild the shell** | settings, state, results, progress marks, stopping, the two calls | captions identical |
| 3. **Improve** | speed and tidier internals, one change at a time | identical, or shown no worse by the engine's own review method |

* **"Identical"** is checked by running old and new code over the same recordings on the same machine: the engine's test sets and the 101 real videos, by the method in the engine's `docs/VERIFY.md`.
* **Where the move is checked** ([0101](decisions.md#the-engine)): on Modal's GPU, old and new in the same container. The pilot set of 35 videos runs twice, first through the moved core alone (step 1), then through `process` (step 2). The full set runs once, through the moved core: `process` wraps it and changes nothing it computes. Then on our server's CPU, one at a time, three recordings through the whole system ([0108](decisions.md#scope-and-way-of-working)), for what only the CPU does: the acoustic model in int8, the compiled model, the second ear on the CPU.
* **One change at a time:** if steps 1 and 2 happen together and a caption changes, we can't tell which did it.
* **What moves along:** the checking tools (`checks/`), since engine work continues in the new repository. The recordings stay outside git. The history of what was tried and rejected stays in the engine's `docs/ISSUES.md` and must stay easy to find.
* **While the move goes on,** fixes made in the old engine must be carried across. A short freeze of the old engine is simpler.

## Speed ideas

Ideas, not decisions. Each must be measured and keep the captions right.

| # | idea | why | risk |
|---|---|---|---|
| 1 | **Stop early when there is no recitation** | such audio costs a full run (F18), and a social platform would have much of it | stopping on a real recitation; the miss rate must be near zero (M1) |
| 2 | **Share models between the jobs of a GPU container**, and go back to two jobs per container | each process holds its own copy (F10); the second needs 30 s after a cold start (F9) | a bigger change to how the engine runs; must give identical captions (M2) |
| 3 | **Fewer or grouped Whisper calls** | each call costs about the same however short the clip | grouping can change the output |
| 4 | **Faster start of a process** | loading libraries takes about 10 s; some compiled code can be prepared ahead | low |

**Tried and rejected** in the engine's rounds, not to repeat without new evidence (details in its `docs/ISSUES.md`, `TIMING.md`, `CONCURRENCY.md`): reading several audio windows in one go (changed close decisions on noisy recordings); lower-precision arithmetic on the GPU (changed output for a small gain); merging several jobs into one model call (padding changes words and times); only the acoustic model on Modal and the rest on our server (5–8× slower end to end). Running two jobs as threads in one process was impossible while state was global; the new shell removes that obstacle.
