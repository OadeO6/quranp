# Product and scope

## What we are building

A system that takes a video or audio file, finds the Quran recitation in it, and returns captions: which verse words are recited, when, and their translation.

**The focus now** is everything between a request and its result: taking the request, orchestrating the work over CPU servers and Modal, following progress, keeping records, monitoring, and returning the result ([decision 0039](../decisions/0039-focus-request-to-result.md)).

## Who will use it

1. **First: a simple auto-caption mobile app.** Little traffic at first. It is a small MVP to test the market.
2. **Right after a successful launch: a social platform for Quran videos**, used in many countries. Every posted video will go through this system, and people scrolling will see the results.

The second product is why the system must be able to grow without a redesign. It is not being designed now: see [social-platform-in-mind.md](social-platform-in-mind.md).

## In scope now

* The processing system: interface, orchestration, queues, machines, progress, records, monitoring.
* Packaging the engine so it can serve real users.

## Later

* **Business logic of the backend**: accounts, plans, free minutes, payments, spending limits, and who gets CPU or GPU. It will call this system. Ideas are kept in [later](../later.md).

## Out of scope

* **The front end**, including putting captions into a video. We provide the result; what the front end does with it is its own responsibility ([decision 0013](../decisions/0013-front-end-out-of-scope.md)).
* **Designing the social platform** ([decision 0014](../decisions/0014-social-platform-in-mind-only.md)).

## Where we are

System design, by discussion. Nothing is being built yet. The working engine is in `~/quran_exp/engine1-fork`. It grew out of experiments, and its structure should not be copied ([decision 0012](../decisions/0012-rebuild-engine-cleanly.md)).
