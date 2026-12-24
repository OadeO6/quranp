# What each service stores

*Draft.* *Requests* and the job system each have their own database, and neither reads the other's. Inside *requests*, the *files* and *translations* modules each have their own tables ([0063](../decisions/0063-three-systems.md)). All IDs are ours. There are no names, titles or personal details anywhere.

| service | table | one row per | main contents |
|---|---|---|---|
| **files** | `file` | stored file | our ID, video, kind, place, size, file hash, audio |
| | `audio` | distinct sound | audio hash, length, place of the working audio, extractor version |
| **jobs** | `job` | piece of background work | kind, **key**, state, tries, next try at, input, place of the result. For processing also: mode asked, mode now, turn key, build wanted |
| | `attempt` | try on a worker | job, worker, state, last sign of life, error, last known state of the code |
| | `event` | thing that happened | job, attempt, kind, time, data |
| | `worker` | plugged-in worker | name, what it takes, build, places, last seen, allowed or not |
| **translations** | `source` | source | language, status, credit line |
| | `translation` | processing result and source | translation version, place |
| **requests** | `request` | thing asked for | file, mode, sources, options, state, job, idempotency key |
| | `time_record` | finished request | the seconds spent in each place ([jobs-and-events](jobs-and-events.md)) |
| each | `to_send` | event not yet delivered | written together with the change it reports |

## The key that prevents double work

A processing job's key is made of the audio hash, the options that change processing (waqf), and the lowest engine version still accepted. **The same key gives the same job**, whether it is waiting, running or finished long ago, on CPU or GPU. The database allows only one, so two requests in the same instant can't start two. `force` makes a new job on purpose.

This is why reuse, joining a running job and repeating a call safely all work with one mechanism.

Background jobs follow the same rule with a key of their own kind. An `extract` job's key is the file hash plus the extractor version ([0059](../decisions/0059-all-background-work-is-jobs.md)).
