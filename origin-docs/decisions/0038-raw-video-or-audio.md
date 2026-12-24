# 0038. Processing takes a raw video or an audio file

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** The client app is planned to separate audio from video. Up to three files can then exist for one video: the raw video, the audio, and the video without sound.

**Decision.** All three may be stored. The processing system uses only a raw video or an audio file, and handles both.

## Why

* It works whether or not a client can separate the audio.
* A separate audio file is much smaller to fetch than a video.

## Other options

* **Audio only:** simpler for us, but every client would have to separate it.

## What it costs us

Two ways in, which must give the same result. That holds only if the client separates the audio properly (F29).

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/files.md](../design/files.md)
