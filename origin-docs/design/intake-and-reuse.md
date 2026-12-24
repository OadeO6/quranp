# Recognising audio, and never processing it twice

## Before the queue

The *files* module has this done once per file, as a background job of the kind `extract` ([decision 0059](../decisions/0059-all-background-work-is-jobs.md)). That job has a queue of its own, so it never waits behind processing, and it takes well under a second for a minute of audio (F31):

1. Take the separate audio file if the video has one, otherwise the raw video ([files](files.md)).
2. Check that it can be read and is within the length limit. A bad file is refused here, before it costs anything.
3. Extract the audio in the one form the engine uses: 16 kHz, mono.
4. Store that as the working audio. The original file stays where it is.
5. Identify the audio.

Doing this first means paid GPU time is never spent decoding video. It also means the length is known before scheduling, so we can estimate the wait and avoid sending a long recording to a machine without enough memory.

## Two identities

| identity | what it is | what it catches |
|---|---|---|
| **file hash** | hash of the file as received | exactly the same file again. Checked first, and it saves the extraction |
| **audio hash** | hash of the extracted 16 kHz audio | the same sound in another file, for example a video and the audio copied out of it into an `.m4a` file (F29) |

The **audio hash** is the one results are stored under. The version of the extractor counts as part of it: another ffmpeg version may decode slightly differently. That can cause a repeat, never a wrong match.

## When a result is reused

* A stored processing result is reused **whichever mode made it**. CPU and GPU results had the same words on 710 of 729 recordings and were equally accurate overall (F13), so neither is the "better" one.
* It must come from an engine version we still accept. Raising that minimum is how a serious fix reaches old results ([results-and-versions](results-and-versions.md)).
* `force` processes it again anyway.
* **Same audio, twice at once:** the second request joins the running job.
  * If the waiting job is in the CPU queue and the new request asks for GPU, the job moves to the GPU queue, so the second person doesn't inherit the slower wait.
* **Another translation source** never needs the audio again ([engine-package](engine-package.md)).

All of this rests on one mechanism: the same audio with the same options has the same **key**, and one key is one job ([specs/data.md](../specs/data.md)).

## Limits of this

A re-encoded or trimmed copy has a different audio hash and is processed as new. That costs money but is always correct. Recognising such copies is set aside for later ([social-platform-in-mind](../context/social-platform-in-mind.md)).

Decisions: [0009](../decisions/0009-never-process-twice.md), [0023](../decisions/0023-two-hashes.md).
