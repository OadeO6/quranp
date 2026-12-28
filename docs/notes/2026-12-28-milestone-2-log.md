# 2026-12-28: building milestone 2, the log

Kept by the building session as it goes, one section per part: what was built, how it was verified, what each review round found. The brief is [the handover](2026-12-28-milestone-2-handover.md); the goal is [milestone 2](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu).

**How a part gets done:** built with its tests, verified for real, then reviewed by a subagent with a fresh context, again and again until nothing that matters is left.

## Agreed with the design session before the start

* **The parts**, in this order: CI and the light engine parts; the engine move; the engine's outside; contracts and Jobline; the files path; translations and result format 1; requests; the CPU agent; the command-line tool; across systems; closing. Translations come before requests, unlike in the brief, so that requests can be tested all the way to `done`.
* **Whose request fails** when a mode can't work: [0089](../decisions.md#the-job-system).
* **The key of an `extract` job:** [0090](../decisions.md#the-three-systems).
* **Releases and reruns:** [0091](../decisions.md#the-job-system).
* **The caption gate** runs on the pilot set, and on the engine's own long recordings of about 20 and 58 minutes, one at a time and at low priority. Every sample video is 90 s or shorter, so the pilot set alone would say nothing about long ones.
* **The moved core keeps its formatting**, outside ruff and strict mypy, in one clearly bounded place.
* **History:** after the engine's history is imported, `main` is merged into this branch instead of rebasing it, because a rebase would flatten that history.
* **This machine is shared.** Free memory is checked before each replay; when an engine process wouldn't fit, the replay waits. This work's local stack has a name and ports of its own.

## Open, for the GPU milestone

* **A job already moved to the GPU when the GPU stops working**, while requests that asked for CPU still hold it. It should go back to the CPU queue instead of failing them ([0089](../decisions.md#the-job-system)). Milestone 2 has no GPU worker, so it can't happen yet.

## Open, for the owner

* **Where the caption gate may run**, the pilot set included. On 2026-12-28 this machine had about 100 processes waiting for 4 processors, 60 % of its time taken by the host and 6.7 GB swapped out: in 38 minutes the old engine didn't finish one recording of 30 s. The design session stopped the replay and asked the owner. **No engine runs here until it says where.** Parts 2, 3 and 8 can't be called done before that; what needs no engine goes on.

## Part 1: CI, the engine's light parts, the bundle

**Built:** `quran_engine.audio`, `quran_engine.translate`, `quran_engine.result`, the bundle's manifest and its check; CI that tries downloads again and keeps Go's cache also after a failure; the imported core in one place ([0092](../decisions.md#the-engine)).

**Shown:** the texts of all 15 sources are identical to the old engine's for the 1,090 captions of the 101 stored results. Translating loads no speech library and opens no file the manifest doesn't list for it.

**First review** (reproduced by the reviewer on small files). Three things that mattered, all in `audio.py`:

1. A length guessed from the bit rate refused good recordings: 20 s of bare AAC that began quietly were taken for 196 s. Only a stated length refuses early now; the check after the extraction catches the rest.
2. Our own trouble was called `not_audio`, for good: ffmpeg killed for lack of memory, or a full disk. It is a `ToolError` now, and the job is tried again. A crash of the decoder stays the file's fault.
3. A damaged FLAC could be returned as a success, because libsndfile says nothing when its last write fails. The file is written aside, read back, compared and only then put in place.

Smaller: a list file was opened by ffprobe before it was refused, and the answer told whether the file it named existed; an `.m4a` with a time scale of zero raised `ZeroDivisionError`; no test noticed changed samples under the same extractor version (now one with a known identity does); the core silenced all warnings of the backend; the bundle check ignored files too many; the manifest test named three files where it now names what every source and model needs. **ffmpeg's samples depend on whether the processor has FMA**, found by the reviewer: now in [engine](../engine.md#the-light-parts-and-the-bundle).

**Second review:** nothing critical; five things worth fixing, all reproduced and fixed. The core takes some failures for an answer: when ffmpeg was killed only while it looked for channels that cancel each other, a recording became silence and was stored as a success. `audio.py` now starts the core's programs itself, and raises at once when one didn't come to its own end. Time stamps that begin late (a piece of a broadcast) made short files look hours long. ffmpeg answers a request to stop with 255, which counted as the file's fault. Two more kinds of damaged files ended as our fault. The replay skipped a second recording of the same name and counted it as done.

**Third review:** the first form of that fix only looked at exit codes, so a look that timed out or never started still turned a recording into silence. It is now one place that every program goes through, without a lock or a state; what it raises passes through the core, which swallows everything else. Pieces of live broadcasts as MP4 looked hours long as well. Whether a decoder was ended for computing too long is decided for each program, not from a sum.

**Fourth review:** the same hole a third time. ffmpeg has more ways to say that the machine is short of something, and one of them still made silence. Until then I had listed the failures that are ours; now it is the other way round, and the core only gets to see programs that did their work. An MP4 written in pieces could be cut to its first piece. Two tests had stopped being able to fail when the core's module became a private copy.

Known and not handled, because it lies in ffmpeg or in the core, which doesn't change in this milestone: ffmpeg 6.1.1 itself drops the first piece of some MP4s written in pieces, with an edit list of length 0; and a recording whose channels are opposite in a part of it only loses that part or, if it is the first two minutes, usually the rest. If the whole is quiet, the louder part decides, however short it is. And a hum on both channels can hide a voice on opposite ones, if that begins only after two minutes.

**Fifth review:** nothing critical, and still three more ways to silence, all rare: a sound track after the first, two minutes of silence before opposite channels, trouble inside the core's own look. Guarding every way into a mistake doesn't end. So `audio.py` now looks at the **result** as well: if it is nearly silent although one channel isn't, the channels cancelled each other, and it is mixed again. ffmpeg also exits with 0 when it can't read on, and leaves half a recording; it says so, and that is now read.

**Sixth review:** nothing critical. The check of the result was tried with files that aren't compressed, and in AAC, the commonest format, opposite channels leave a noise that was too loud for its limit. It now goes by how much louder one channel is than the mix. When it finds something, the core extracts once more and is told the opposite, instead of being rebuilt beside it.

**Seventh review:** one serious finding, in the new check itself. It compared two sounds of different length, so a short recitation after a very long pause, both in one MP4, would have become silence. Now the whole is extracted both ways, and the other way counts only if it is at least 5 times louder. The tests' voice was a pure tone, which leaves no noise when it is compressed; they passed with limits that would have missed every AAC file.

**Eighth review:** the code is right; opposite channels are found in AAC, MP3, Opus and Vorbis at all usual bit rates, and nothing was taken wrongly with 1 to 16 channels. A test for trouble during the second extraction was missing and is there now.
