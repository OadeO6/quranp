# Engine speed ideas

Ideas, not decisions. Each has to be measured, and has to keep the captions right, before it is adopted. Ordered by how much they might be worth.

| # | idea | why | risk |
|---|---|---|---|
| 1 | **Stop early when there is no recitation** | such audio costs a full run today (F18), and there will be more of it as we grow | stopping on a real recitation; the miss rate must be close to zero (M1) |
| 2 | **Share the models between the jobs of a GPU container** (and with that, go back to two jobs per container, [0058](../decisions/0058-one-job-per-gpu-container.md)) | each engine process holds its own copy (F10), and the second needs 30 s to load after a cold start (F9). Sharing would open the second place from the start ([engine-running](engine-running.md)). On CPU servers most of this already happens by itself (F34) | a bigger change to how the engine runs; must give identical captions (M2) |
| 3 | **Fewer or grouped Whisper calls** | each call costs about the same however short the clip | grouping can change the output |
| 4 | **Faster start of a process** | loading libraries takes about 10 s; some compiled code can be prepared in advance | low |

## Tried and rejected in the engine's rounds

Listed so they are not repeated without new evidence. Details are in the engine's `docs/ISSUES.md`, `TIMING.md` and `CONCURRENCY.md`.

* Reading several audio windows in one go: it changed close decisions on noisy recordings.
* Lower-precision arithmetic on the GPU: it changed the output for a small gain.
* Merging several jobs into one model call: padding and grouping change words and times.
* Only the acoustic model on Modal and the rest on our server: 5–8× slower from start to finish.
* Running two jobs as threads in one process: not possible while per-job state is global. The rebuilt shell removes that obstacle, so this one may be worth another look.
