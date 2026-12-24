# 0045. Everything has our own ID; names are the client's metadata

| status | decided by | date | how sure |
|---|---|---|---|
| current | owner | 2026-12-21 | firm |

**Situation.** An earlier text said that the caller "names a file". The owner pointed out that names mean nothing to the backend or to processing.

**Decision.** Files, videos, audio, requests and results get IDs that we make. File names, titles and similar details belong to the client app. We don't need or store them.

## Why

* Names change, repeat and can contain anything.
* Not storing them also means not having to protect them.

## Other options

* **Use the caller's own IDs:** two callers could use the same one.
* **Keep names for convenience:** sooner or later something would depend on them.

## What it costs us

When looking into a problem, someone has to give us an ID, not a title.

## Would change our mind

Nothing specific yet. A good argument is enough.

## See also

* [design/processing-interface.md](../design/processing-interface.md)
* [design/files.md](../design/files.md)
