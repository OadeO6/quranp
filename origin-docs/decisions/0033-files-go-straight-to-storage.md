# 0033. Files go straight to storage, and are deleted once the audio is extracted

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0037](0037-nothing-deleted-automatically.md) | engineering | 2026-12-21 | firm |

> **Replaced the same day.** The owner does not want files deleted automatically. The other half still holds: files go straight to storage through a private link, never through our program.

**Situation.** Videos from phones are large, and connections are often poor.

**Decision.** The app uploads to file storage through a private, short-lived link, and can continue after a break. After extracting the audio, we delete the uploaded file.

## Why

* A small server is enough, because files never pass through it.
* We don't keep people's videos, which is better for them and cheaper for us.

## Other options

* **Upload through the backend:** simpler to write, but a few large uploads at once would fill the server.
* **Keep the uploads:** useful for looking into problems, but the audio is enough for that.

## What it costs us

If the extraction itself was faulty, the person has to send the file again.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [0037](0037-nothing-deleted-automatically.md)
