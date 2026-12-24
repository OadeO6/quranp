# Asking for processing, and getting the result

What a caller, later our backend's business logic, can do. The exact calls are in [specs/processing-api.md](../specs/processing-api.md).

## What a caller says

| | |
|---|---|
| **which file** | **our ID** for it, given when the file was registered |
| **CPU or GPU** | always the caller's choice ([decision 0040](../decisions/0040-caller-chooses-the-mode.md)) |
| **which source(s)** | translation sources, for example `yusuf_ali`. Without a choice, the default is used |
| **turn key** | whose turn this uses up, so that one user can't block the rest ([queues](queues.md)) |

The system never asks *why* something should run on the GPU. That is a business rule, and lives with the caller.

## We use our own IDs, never names

Files, audio, requests and results are known by IDs that we make. File names, titles and descriptions are for the client app. We don't need them, don't store them and never build anything on them ([decision 0045](../decisions/0045-our-own-ids.md)).

## Sources, not just languages

A translation is chosen by its **source**, a named published work, because one language can have several. The engine already has a list of them with their status and credit line, and a default. We use that list as it is. One marked "unavailable" is refused unless the caller explicitly insists.

## While it runs

A caller can **ask** at any time: the state, the progress, the time spent so far, the expected time left. It can also **be told**: we send an event each time a request changes state ([decision 0042](../decisions/0042-ask-or-be-told.md)). Events can arrive late or twice, so the answer to a question is always what counts.

What end users see, and how a phone is notified, is up to the caller.

## The result

* The recitation (captions with times, Arabic, verse numbers, word times) and, beside it, the text from each source asked for.
* A mark where the engine is unsure, and whether a person should check the result.
* **Our own format, with its own version**, so the engine can change without breaking an app in use ([decision 0034](../decisions/0034-our-own-result-format.md)).
* **"No recitation found" is a normal result**, not a failure.
* Every result leads back to the exact engine that made it.

## Everything is recorded

Each request stays on record with its choices, events, times, worker and result. That is what makes monitoring, comparing engine versions and investigating a complaint possible ([monitoring](monitoring.md)).

## Trying it without any app

A small command-line tool uses the same interface. It uploads a file, shows the progress and saves the result:

```
quranp process recitation.mp4 --mode gpu --source yusuf_ali
```

With it the whole path can be used and tested before any app or business logic exists.
