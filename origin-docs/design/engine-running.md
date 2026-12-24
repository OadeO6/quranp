# Inside a running engine

How the engine reports progress, stops, and shares its models. The outside of the package is described in [engine-package](engine-package.md).

## Where the time goes

Measured on four recordings of 30–90 s on a CPU server (F32):

| part | share of the time | can it count its own progress? |
|---|---|---|
| **listening** (the main model reads the audio) | 49–62 % | yes: windows of 40 s, done out of total |
| **repairing**, two of the passes | 13–35 % | yes: they go through the stretches of sound one by one |
| everything else | 14–26 % | no, but each piece takes at most a few seconds |

So three places are enough to follow almost the whole run.

## Progress: marks

The engine makes a **mark** whenever it completes something it can count: a window, a stretch of sound, a pass. One simple rule covers three needs ([decision 0051](../decisions/0051-progress-marks.md)):

| need | how marks serve it |
|---|---|
| **progress** | marks give the position. Between two marks, the shown progress moves on slowly with the expected time, but never past the next mark |
| **stopping** | at every mark the engine checks whether it should stop |
| **stuck** | no mark for a long time means it hangs |

* **The engine has to make a mark at least every 15 s or so.** On a CPU one listening window takes 13–15 s (F33), and that is the longest single piece. On a GPU a window takes a quarter of a second.
* **Progress never goes backwards.** When a lot of sound stays unexplained, the engine decodes and repairs a second time (F36). We can't know this in advance. If it happens, progress slows down instead of jumping back.
* **"Repair pass 12 of 30" is not shown**, for the same reason: the total isn't fixed.

An earlier page wanted to detect stuck jobs by comparing them with the expected time. Marks are simpler and need no history: a healthy engine is never silent for two minutes, however long the recording.

## Stopping

1. The worker asks the engine to stop.
2. At its next mark, the engine stops and is ready for another job at once, with its models still loaded. That takes up to about 15 s on a CPU, and probably a few seconds on a GPU (not measured).
3. If nothing happens for 30 s, the worker ends the process and starts a new one, which has to load the models again.

## Sharing the models

All models are used through a few narrow functions: read the audio with the main, second or third model; write down what Whisper hears; and compare how well texts fit a sound. The rest of the engine never touches a model directly.

We make that border official: **one small interface, called the "ears", in front of all models** ([decision 0050](../decisions/0050-one-interface-to-the-models.md)). Then it no longer matters to the rest of the engine whether the models live in the same process or in another one.

**On a CPU server there is little left to gain.** The operating system already keeps the largest model in memory only once for all processes. Two engine processes together used 3.2 GB instead of 4.6 GB (F34).

**On a GPU it does matter.** Each engine process holds about 5 GB of GPU memory (F10), and the second one needs about 30 s after a cold start, because it isn't in the snapshot (F9). There are two ways to solve this, and the ears make both possible:

| | two jobs in one process | one process with the models, others that ask it |
|---|---|---|
| after a cold start | both places ready at once, everything is in the snapshot | the light processes start in a few seconds |
| the danger | Python runs only one piece of pure Python at a time, so the jobs may slow each other down | more parts, and data to pass between them |
| needs | no state shared between jobs, which the new shell gives us | the same |

We try the first, because it is simpler, and measure it (M2). **For now this can wait:** each GPU container takes one job ([decision 0058](../decisions/0058-one-job-per-gpu-container.md)), so the question comes back only when we return to two.
