# Files

All files live in object storage. The *files* module of the *requests* service knows where they are, what they contain, and which belong together. It knows them by **our own IDs**; file names and titles are the client's business ([decision 0045](../decisions/0045-our-own-ids.md)).

## What can exist for one video

| file | made by | do we use it? |
|---|---|---|
| **raw video** | the client | yes, if there is no separate audio |
| **audio** | the client, separated from the video | yes, preferred |
| **video without sound** | the client, if possible | no; we only know it may exist |
| **working audio** | us, when the file is first used | internal: the 16 kHz mono sound the engine hears |

The first three belong together as one *video* in our records. A request names the video, or just one file. Processing needs a raw video **or** an audio file ([decision 0038](../decisions/0038-raw-video-or-audio.md)).

## Nothing is deleted automatically

Files stay until someone explicitly asks for their removal ([decision 0037](../decisions/0037-nothing-deleted-automatically.md)). That lets us process old recordings again with a better engine.

Raw videos are by far the largest part of what is stored (F30).

## Why keep a working audio

It could be extracted again each time. We make it once and keep it, because:

* **every machine then hears exactly the same sound.** Different versions of the extraction tool can decode a file slightly differently, and that can change close decisions in the engine;
* its length and identity are needed before the job is queued anyway;
* a small file travels to Modal, instead of a whole video.

## If the client separates the audio, how it does it matters

We compared audio separated from 34 real videos with what we extract from the same videos ourselves (F29):

| how the audio was separated | same sound? | same timing? |
|---|---|---|
| copied as it is into an **`.m4a`** file | yes, bit for bit, in all 34 | yes |
| copied into a bare **`.aac`** file | in 16 of 34 | **no: 18 of 34 were 46–161 ms late** |
| re-encoded into an `.m4a` | no | yes |

* **Copying into `.m4a` is the right way.** It is also the fastest, since nothing is re-encoded.
* **A bare `.aac` file must be avoided.** The information about where the sound starts is lost, so on many videos every caption would be late.
* **Re-encoding works**, but counts as different audio. The same recording sent once as video and once as re-encoded audio would be processed twice.

We can't correct a shifted file ourselves, because nothing in the file shows the shift. How the client does this is its own business, but this has to be part of what we tell its developers.

## Places in storage

```
videos/{video ID}/{file ID}
working-audio/{audio hash}.flac
processed/{job ID}/{attempt}
translations/{job ID}/{source}/{translation version}
```

Because the attempt is part of a processing result's place, two machines working on the same job can never overwrite each other. The database says which one counts.
