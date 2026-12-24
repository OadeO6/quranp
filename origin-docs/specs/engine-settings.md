# The engine's settings: from 133 to a handful

*Draft.* Every environment variable that today's engine reads while running, and what should become of it ([decision 0052](../decisions/0052-few-engine-settings.md)). Listed from the code on 2026-12-21, engine commit `6948987`.

| group | how many | what becomes of them |
|---|---|---|
| choices for one job | 3 | options of the call |
| about the machine | 20 | six settings, given when the engine is loaded |
| tuned numbers | 53 | fixed values in the code, beside what they control |
| switches that are always on | 27 | the switch goes, the behaviour stays |
| switches that are off | 12 | the switch and the code behind it go, after checking each one |
| where to run, servers, Modal, console | 15 | not the engine's business: they belong to the workers, or disappear |
| looking for faults | 3 | one option: "keep a detailed record of this run" |

## What is left

**For each call**

| option | values |
|---|---|
| `process`: `waqf` | off (default), on |
| `process`: `trace` | off (default), on |
| `translate`: `source` | one of the sources |
| `translate`: `allow_unverified` | off (default), on: needed for sources marked "unavailable" |

**When the engine is loaded**

| setting | values |
|---|---|
| `device` | `cpu` or `gpu`. It sets the number format of every model together, so mixtures that were never tested can't happen |
| `threads` | default: one per physical core, for every engine process, so that a job running alone has the whole machine ([0004](../decisions/0004-two-jobs-at-a-time.md)) |
| `models` | folder of the model bundle |
| `third_model` | on (default), off to save memory |
| `memory_limit` | default: what the machine has |
| `precompile` | on for a worker, off for a single run |

The scratch folder is given with each job.

## Why the tuned numbers become fixed

They were found by testing on hundreds of recordings, together. Changing one from outside gives an engine that nobody has checked, and `build` would not show it. To try another value, change the code: that makes a new build, which is compared with the old one like any other.

## The complete list

**Choices for one job:** `QURAN_FORCE_UNVERIFIED`, `QURAN_TRANSLATION`, `QURAN_WAQF`

**About the machine:** `MKL_ENABLE_INSTRUCTIONS`, `QURAN_CTC_ACCEL`, `QURAN_CTC_DEVICE`, `QURAN_DEVICE`, `QURAN_EAR2_DEVICE`, `QURAN_EAR2_PARALLEL`, `QURAN_EAR3`, `QURAN_EAR3_DEVICE`, `QURAN_FFMPEG`, `QURAN_LL_DEVICE`, `QURAN_MEM_GUARD`, `QURAN_MEM_LIMIT_GB`, `QURAN_MEM_WATCHDOG`, `QURAN_THREADS`, `QURAN_WARMUP_SEC`, `QURAN_WHISPER_CACHE`, `QURAN_WHISPER_COMPUTE`, `QURAN_WHISPER_DEVICE`, `TORCHINDUCTOR_CACHE_DIR`, `TORCHINDUCTOR_COMPILE_THREADS`

**Tuned numbers**, with today's value: `QURAN_ALT_MARGIN` 1.0, `QURAN_CTC_HOP` 36, `QURAN_CTC_TRIM` 2, `QURAN_CTC_WIN` 40, `QURAN_DUP_GAP` 0.45, `QURAN_E4_G` 4.0, `QURAN_E4_MAX` 10, `QURAN_EN_BLOCK_MARGIN` 3.0, `QURAN_EN_EDGE_MARGIN` 0.4, `QURAN_EN_EDGE_MARGIN_LEFT` 0.5, `QURAN_EN_EDGE_ORPHAN_HARD` aux, `QURAN_EN_EDGE_ORPHAN_LEFT` auto, `QURAN_EN_EDGE_PIVOT` 0.5, `QURAN_EN_EDGE_SUPPORT` 0.0, `QURAN_EN_NONEMPTY` 0.15, `QURAN_HEAD_FRAC` 0.7, `QURAN_HEAD_LET` 2.5, `QURAN_HEAD_MAX` 3.0, `QURAN_HEAD_MIN` 0.2, `QURAN_HOMOPHONE_CAP` 8, `QURAN_LEN_PRIOR` raw, `QURAN_M_MARGIN` 0.5, `QURAN_NEURAL_LAYER` 8, `QURAN_NEURAL_MODEL` xlm-roberta-base, `QURAN_NEURAL_TAU` 0.07, `QURAN_NEURAL_W` 1.0, `QURAN_NOM_K` 4, `QURAN_NOM_REL` 0.6, `QURAN_NOM_ZTIE` 0.3, `QURAN_PAUSE_TAU` 0,0,0.5, `QURAN_PIVOTS` TRN.DEFAULT, `QURAN_PIVOT_DF` 1.0, `QURAN_PIVOT_RATE` 4.0, `QURAN_PIVOT_W` 1.0, `QURAN_PIVOT_WF` os.environ.get('QURAN_PIVOT_W', '1.0'), `QURAN_QENGINE` onednn, `QURAN_ROBUST_SIGMA` 0.01, `QURAN_SEG_MODE` 4, `QURAN_TAIL_AFTER_DIP` 1.0, `QURAN_TAIL_BRIDGE` 0.6, `QURAN_TAIL_LET` 2.5, `QURAN_TAIL_MAX` 10, `QURAN_TAIL_PER` 0.8, `QURAN_TAIL_REL` 15, `QURAN_TAIL_RUN` 0.25, `QURAN_TAIL_START` 0.3, `QURAN_W_SCORE` -5.0, `QURAN_W_ZHI` 3.0, `V2_CAP_BASE` 1.0, `V2_CAP_FLOOR` 2.5, `V2_CAP_PER` 0.3, `V2_PAUSE_MIN` 0.45, `V2_PAUSE_SHRINK` 10

**Always on:** `QURAN_CHUNKS`, `QURAN_EDGE`, `QURAN_EDGE_E4`, `QURAN_EN_BLOCKS`, `QURAN_EN_BRACKET`, `QURAN_EN_BRACKET_MODE`, `QURAN_EN_EDGE`, `QURAN_EN_EDGE_HARD`, `QURAN_EN_EDGE_ORPHAN`, `QURAN_EN_NOBREAK`, `QURAN_EN_REBALANCE`, `QURAN_EN_UNION`, `QURAN_HEAD`, `QURAN_NEURAL`, `QURAN_PASS_F`, `QURAN_PASS_G`, `QURAN_PASS_M`, `QURAN_PASS_Q`, `QURAN_PASS_T`, `QURAN_PASS_X`, `QURAN_TAIL`, `QURAN_TIGHT`, `QURAN_VERSE_BREAK`, `QURAN_WSCORE_BATCH`, `QURAN_W_LEAD`, `QURAN_W_ONSET`, `VF_ADAPTIVE`

**Off:** `QURAN_ATOMS`, `QURAN_ATOM_MATCH`, `QURAN_CTC_QUANT`, `QURAN_EN_EDGE_DEFAULT`, `QURAN_EXTRACT`, `QURAN_NEURAL_DEFAULT`, `QURAN_NEURAL_ONLY`, `QURAN_PIVOT`, `QURAN_PROFILE`, `QURAN_ROBUST_K`, `QURAN_SEG_EPS`, `QURAN_STRICT_EXTRACT`

**Not the engine's business:** `HF_TOKEN`, `MODAL_PROFILE`, `QURAN_BACKEND`, `QURAN_CONCURRENCY`, `QURAN_MODAL_ACCOUNTS`, `QURAN_MODAL_PYTHON`, `QURAN_MODAL_SETTINGS`, `QURAN_MODAL_TIMEOUT`, `QURAN_REMOTE_START_TIMEOUT`, `QURAN_REMOTE_TIMEOUT`, `QURAN_SLOT_PARAMS`, `QURAN_SSH`, `QURAN_STAGE_DIR`, `QURAN_STAGE_INPUT`, `QURAN_WORKER_CHILD`

**Looking for faults:** `QURAN_EDGE_DEBUG`, `QURAN_TRACE`, `QURAN_W_LEAD_LOG`

**This sorting is a first pass.** A script made it from the default values, with only the machine, job and server groups picked by hand. Some tuned numbers belong to switched-off code and should go with it, for example `QURAN_ROBUST_SIGMA` and `QURAN_QENGINE`. Before anything is removed, its history in the engine's `docs/ISSUES.md` should be read.
