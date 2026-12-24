# 0043. FastAPI for the requests service

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** Django had been proposed mainly for its accounts and admin pages. Neither is needed for the processing system alone.

**Decision.** The *requests* service, the door for callers, is written in Python with FastAPI. The owner agrees. Other Python services can use it as well.

## Why

* The interface is small: about ten calls.
* It describes its own interface in a form other languages can read, which services in different languages need.
* If it proves the wrong choice, only this service changes.

## Other options

* **Django:** its strengths are parts we don't need here. It remains a good candidate for the business backend.
* **Go or Node:** a second language beside the engine for no clear gain.

## What it costs us

We choose the database layer and its migration tool ourselves.

## Would change our mind

Whoever builds it knows another Python framework much better.

## See also

* [specs/processing-api.md](../specs/processing-api.md)
* [0047. Modular services, each in the language that suits it](0047-modular-services.md)
