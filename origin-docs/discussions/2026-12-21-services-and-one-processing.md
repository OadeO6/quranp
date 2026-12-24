# 2026-12-21: modular services, and processing as one piece

The owner's reaction to [the design from request to result](2026-12-21-focus-on-processing.md).

## What the owner said

* **Names** of files are metadata for the client app. They mean nothing to the backend or to processing; we have our own identifiers. → [0045](../decisions/0045-our-own-ids.md)
* **Processing doesn't have separate steps** that could be resumed. It is one thing. Steps were only asked for to show progress. The only two really separate parts are processing and making the translation for a source. → [0046](../decisions/0046-two-pieces-of-work.md)
* **Modal accounts** need no discussion about their order: any account should be easy to plug in. → [0049](../decisions/0049-workers-plug-in.md)
* **Alerts:** better discussed when we are about to build them, but things have to be modular. → [monitoring](../design/monitoring.md)
* **FastAPI:** yes. But we don't have to use Python for everything: a modular microservice architecture. → [0047](../decisions/0047-modular-services.md)

## What changed because of it

* The eight steps of a request became two pieces of work with a little bookkeeping around them.
* Our split of the engine into an "expensive" and a "cheap" half is gone. It needed a code change; the owner's cut is where the engine already separates.
* CPU servers and Modal accounts used to be handled in two different ways. Now both are workers with one protocol, and nothing outside a connector knows that Modal exists.

## What we considered

* **Where to cut the services.** Four, because each has data of its own or different needs. A separate service for scheduling, watching or progress was rejected: they would all need the same data. → [0048](../decisions/0048-four-services.md)
* **Which language where.** Everything next to the engine or Modal stays in Python. Only *jobs* gains from another language, and we proposed Go. The owner answered (2026-12-21) that Go, Python, Rust and TypeScript are all fine, so it is Go. → [services](../design/services.md)
* **Identifying the audio before the queue.** This stays outside processing, although it is a kind of preparation. It takes under a second for a minute of audio, and saves starting a GPU for something we already have.
* **A message broker.** Not for four services.
