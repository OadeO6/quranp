# How our services call each other

*Draft.* Three rules hold for every call here ([services](../design/services.md)):

* asking the same thing twice gives the same answer and starts nothing new;
* a call that takes longer than a moment answers "accepted", and an event follows;
* every call and every event carries a W3C Trace Context (`traceparent`), so one request can be followed everywhere ([job-system](../design/job-system.md#its-interfaces-all-standard)).

## requests → files

| call | answer |
|---|---|
| register a file (kind, video) | our file ID, video ID, upload link |
| which audio is this file, or this video? | audio hash, length, place of the working audio; or "accepted" |

**Event** `audio_known`, or `audio_failed` with `file_not_found`, `not_audio` or `too_long`.

## requests → jobs

| call | answer |
|---|---|
| process this: key, place of the audio, length, options, mode, turn key, `force` | job ID and state. If it is already done, the place of the result |
| how is this job doing? | state, progress, times |
| I no longer need this job | the job is cancelled when nobody else needs it |
| how long is the wait? | seconds, for CPU and GPU |

**Event** `job_changed`, each time the state changes.

*Jobs* sees the audio only as a place in storage that it hands to a worker, and the result as a place the worker fills. It never opens either.

## requests → translations

| call | answer |
|---|---|
| text for this result from this source | the text |
| which sources are there? | sources with language, status and credit line |

This is answered directly. No event is needed.

## Changing a contract

* The description and example messages of each call live in `contracts/`. The tests on **both** sides use the same examples, so a mismatch shows up before anything is deployed.
* A message may gain fields; the receiver ignores what it doesn't know. Services can then be updated one at a time, in any order.
* Removing a field or changing its meaning takes three steps: send both, move everyone over, remove the old one.
