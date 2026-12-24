# Facts and numbers

The one home for numbers. Other files refer to them by ID. When something is measured again, update it here and check the files that mention its ID.

**Kinds:** *measured* (we ran it), *read* (seen in the code), *published* (a provider's page), *estimate* (worked out from other facts), *assumed* (a guess that needs checking).

Engine paths are under `~/quran_exp/engine1-fork/`.

## Speed

| ID | fact | kind | source |
|---|---|---|---|
| F1 | CPU server (4 vCPU, 16 GB), 2 jobs at a time: 17.4 min of audio in 280 s, about 3.7× real time. One job at a time: 324 s. | measured 2026-12-13 | `docs/CONCURRENCY.md` |
| F2 | One GPU container (Modal A10G), 17 recordings, 61 min of audio, 2 jobs at a time: 95.8–110.5 s across runs, about 33–38× real time. One at a time: 156–164 s. | measured 2026-12-13/14 | `docs/CONCURRENCY.md` |
| F3 | A lone 3 min recording: about 67 s on this CPU server; median 5.6 s on a warm GPU container. A 1–2 min recording on the GPU: median 3.7 s. | measured | `docs/CONCURRENCY.md`, `docs/TIMING.md` J |
| F32 | Where a CPU run spends its time, on four recordings of 30, 60, 90 and 90 s (22, 49, 91 and 74 s in all): listening 49–62 %; listening plus the two longest repair passes (U and W) 74–86 %. | measured 2026-12-21 | instrumented run on the t3 server |
| F33 | The longest single piece of work on a CPU is one listening window, 13–15 s. Next are the second model (3–4 s for up to 90 s of audio) and one repair pass (up to 2.4 s). On a GPU a window takes 0.25 s. | measured 2026-12-21; GPU 2026-12-07 | same run; `docs/TIMING.md` I |
| F4 | Two GPU jobs sharing a container each take about 17–39 % longer than alone. | estimate from F2's totals | see M6 in open questions |
| F5 | On a GPU, much of a request is CPU work after the acoustic model (20 min clip, older code: 48 s of 69 s). | measured 2026-12-07 | `docs/TIMING.md` I |

## Starting and stopping

| ID | fact | kind | source |
|---|---|---|---|
| F6 | A cold GPU request, restored from the memory snapshot, took 11.3 s including its work. The restore alone is about 7 s by the owner's figure, 4–6 s in an earlier measurement. | measured | `docs/CONCURRENCY.md`, `docs/TIMING.md` J |
| F7 | Right after a deploy, before the snapshot exists, cold starts take 35–90 s. | measured | `docs/PROJECT.md`, engine `AGENTS.md` |
| F8 | A container that stops itself 5 s after its last request is gone about 17 s after it, and is billed until then. | measured 2026-12-09 | `docs/PROJECT.md` |
| F9 | The container's second engine is not in the snapshot. It needs about 30 s to load after a cold start. | measured | `docs/CONCURRENCY.md` |

## Memory

| ID | fact | kind | source |
|---|---|---|---|
| F10 | Each engine process holds its own models: 3–4 GB of RAM on a CPU, about 5 GB of GPU memory. On a CPU, part of that is shared: see F34. | measured | `docs/CONCURRENCY.md` |
| F34 | On a CPU the operating system keeps the main model in memory once for all processes. With the main model, Whisper and the second model loaded, one process used 2.3 GB, and two used 3.2 GB together; 1.4 GB was shared. *Not measured with the precompiled model that the worker uses.* | measured 2026-12-21 | two processes on the t3 server |
| F11 | A 58 min recording peaked at 6 GB. | measured | `docs/CONCURRENCY.md` |

## How today's engine behaves

| ID | fact | kind | source |
|---|---|---|---|
| F12 | One process can only run one job at a time: per-job state sits in module globals and environment variables. | read | `docs/CONCURRENCY.md` |
| F13 | CPU and GPU runs gave the same words on 710 of 729 recordings, with equal accuracy overall (missing 476 against 482, wrong 481 against 482). | measured 2026-12-07 | `docs/TIMING.md` I |
| F14 | A result can be given another translation without the audio, from the result file alone. | read | `tools/retranslate.py` |
| F15 | Choosing the caption breaks **does need the audio today**: a check for a new attack after a dip reads the sound file again. The confidence flag also needs the acoustic model's output. | read 2026-12-21 | `tools/seg2.py:62`, `tools/qjson2.py:215` |
| F31 | Extracting the 16 kHz audio of a 60 s video: 0.4 s. Choosing its caption breaks: also about 0.4 s. | measured 2026-11 | `docs/TIMING.md` A |
| F16 | The waqf option changes only the caption breaks. | read | `tools/seg2.py` |
| F17 | The displayed translation does not change where captions start and end. | measured on 8 videos | `docs/LICENCES.md` |
| F18 | Audio without any recitation still costs a full run (20 s of noise: 22 s on a CPU). | measured 2026-11 | `docs/TIMING.md` F |
| F19 | The runtime is 55 modules, about 11,100 lines, out of some 240 files in `tools/`; 62 when counting the parts that choose machines. It reads 133 environment variables. | read 2026-12-21 | import scan; [the list](../specs/engine-settings.md) |
| F36 | When sound stays unexplained, the engine decodes again with more candidate verses and repeats the repair passes, so their number isn't fixed. | read 2026-12-21 | `tools/analysis2.py`, `analyze_full` |

| F26 | Changing the translation of a finished result (3 recordings of 44–90 s, 3 languages): 6–33 ms once loaded, up to 2.4 s the first time. 0.9 GB of memory with three languages loaded, and the speech models' library is not needed. | measured 2026-12-21 | `tools/retranslate.py`, on the t3 server |
| F28 | Of the engine's 16 translations, **2 are cleared for commercial use, both English** (Yusuf Ali, Pickthall). 12 are unclear and 2 unavailable. | read 2026-12-21 | `data/translation_sources.json` |

| F29 | Audio separated from 34 real videos, compared with our own extraction from the same videos. Copied into `.m4a`: identical in all 34. Copied into a bare `.aac`: identical in 16, 46–161 ms late in 18. Re-encoded into `.m4a`: never identical, no shift found. | measured 2026-12-21 | engine's `tools/audio_extract.py`, on 34 of the sample videos |

## Modal: limits and prices (read 2026-12-21)

| ID | fact | kind | source |
|---|---|---|---|
| F20 | Starter plan: no monthly fee, $30 of credit a month, at most **10 GPUs at once**. Team: $250 a month, $100 of credit, 50 GPUs. | published | [pricing](https://modal.com/pricing) |
| F21 | A10 $0.000275/s, CPU $0.0000131 per core per second, memory $0.00000222 per GiB per second. Our container (A10, 4 cores, 16 GiB) comes to about **$1.31 an hour**. The engine's docs say $1.42, from an earlier price. | published; sum is an estimate | [pricing](https://modal.com/pricing) |
| F37 | A Modal call may run for up to 24 hours (default 5 minutes). Container start-up has a time limit of its own. | published, read 2026-12-22 | [timeouts](https://modal.com/docs/guide/timeouts) |
| F38 | Modal has a queue built in. A running function can put items into it and the caller reads them; items of up to 1 MiB, kept for a day after the last one. Included in the price. | published, read 2026-12-22 | [Queue](https://modal.com/docs/reference/modal.Queue), [pricing](https://modal.com/pricing) |
| F22 | A started call has an ID. Its result can be fetched with that ID for up to 7 days, and the call can be cancelled. | published | [job queue](https://modal.com/docs/guide/job-queue), [FunctionCall](https://modal.com/docs/reference/modal.FunctionCall) |
| F23 | Containers can be interrupted by Modal (preempted), rarely. | published | [pricing](https://modal.com/pricing) |
| F24 | Choosing a region costs 1.15–1.75× the base price. | published | [pricing](https://modal.com/pricing) |

## File storage

| ID | fact | kind | source |
|---|---|---|---|
| F30 | Per minute, on 34 sample videos (small ones, already compressed by social apps): video 3.0 MB, its separated audio 0.5 MB, our working audio 1.3 MB. Videos straight from a phone will be far larger; not measured. | measured 2026-12-21 | same test as F29 |
| F27 | Cloudflare R2: downloads free; 10 GB free, then $0.0185 per GB a month. | published 2026-12-21 | [pricing](https://developers.cloudflare.com/r2/pricing/) |

## Assumed

| ID | assumption | to check |
|---|---|---|
| F25 | A 4 vCPU / 16 GB cloud server costs about $0.17 an hour. | prices of real candidates, M4 |
