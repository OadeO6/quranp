# Research: Modal

*Terms read 2026-12-12, the other pages 2026-12-21. Prices and limits change: check again before relying on them. Numbers used in the design are in [facts](../context/facts.md) (F20–F24).*

## Can we use several accounts?

From Modal's [terms of service](https://modal.com/legal/terms). This is our reading, not legal advice.

* We found nothing about how many accounts a person or company may have.
* Section 1.2 says free use can come with extra restrictions.
* Section 1.6 lets Modal suspend access when it needs to enforce its rights.
* Section 1.3(c) forbids letting third parties use Modal directly. Our users never do: they talk to our backend.
* Section 1.1 speaks of use for the customer's "internal business". A paid product probably fits, but it is worth asking Modal or a lawyer before launch.

**What we take from it.** Several accounts are not clearly forbidden. Accounts made mainly to collect free credit could be suspended, perhaps all together. The system must keep working if that happens.

## Limits that matter

* Starter allows 10 GPUs at once and Team 50 ([pricing](https://modal.com/pricing)).
* Containers can be interrupted, though rarely.
* Choosing a region costs 1.15–1.75× more, so we don't choose one without a reason.

## How calls work

* A call to a deployed app can be started without waiting, and gives an ID ([job queue guide](https://modal.com/docs/guide/job-queue)).
* The result can be fetched with that ID for up to 7 days.
* A call can be cancelled ([FunctionCall reference](https://modal.com/docs/reference/modal.FunctionCall)).

## Several jobs in one container

[Modal's guide](https://modal.com/docs/guide/concurrent-inputs) describes a maximum per container and a lower target that decides when more containers start. It doesn't say that running containers are always filled first. In the engine's own test, six jobs at once became three containers with two jobs each.

## How long a call may run

From 1 second to 24 hours; 5 minutes if not set. Starting a container has its own time limit ([timeouts](https://modal.com/docs/guide/timeouts), read 2026-12-22). A container that works through many jobs in one call is therefore possible ([jobs-service](../design/jobs-service.md)).

## A queue for progress

Modal has a queue built in. A function puts items into it, and the caller reads them; items of up to 1 MiB, kept for a day after the last one, included in the price ([Queue](https://modal.com/docs/reference/modal.Queue)). A call can therefore report progress without contacting our services.

## Other languages than Python

There are libraries for JavaScript and Go, in beta. They can call deployed functions; *defining* functions will "likely remain exclusive to Python" ([guide](https://modal.com/docs/guide/sdk-javascript-go), read 2026-12-21). So our Modal side stays in Python.

## Not checked

* Whether GPU snapshots are still called experimental; that comes from the engine's notes.
* The engine asks for an "A10G" and the price page lists an "A10". We assume they are the same card.
