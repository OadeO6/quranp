# 2026-12-22: the jobs service in depth

## What the owner said

Continue the design discussion.

## What we chose to look at

Every part already had a first version. The most delicate one is the *jobs* service, which decides what runs where. Two open points were inside it:
* how a GPU container with two places gets its jobs (Q23);
* how a new engine version reaches every server and account.

## What we considered

* **Modal choosing the container**, as today, against **containers asking for work.** Modal can't see our other accounts, so filling running containers first across accounts would need extra machinery. Its containers also need their own routing between two engines. When each place asks for itself, both problems disappear. We checked that a Modal call may last up to 24 hours (F37), which makes this possible. → [0054](../decisions/0054-containers-ask-for-work.md)
* **The risk this brings:** we start containers ourselves, so one that wrongly stays alive costs money. Three limits now guard against it.
* **Who hands out jobs.** One placer at a time, so that turns and limits are exact. → [0055](../decisions/0055-one-placer.md)
* **How a new build is switched on.** One current build, installed everywhere first. Tying each job to a build was rejected: during a switch, waiting jobs could find no place. → [0056](../decisions/0056-one-current-build.md)
* **Extracting audio without fetching the whole video** (Q20). Not worth it, because sound and pictures alternate through the whole file.

## What came out of it

* A new page, [jobs-service](../design/jobs-service.md).
* The [worker protocol](../specs/worker-protocol.md) rewritten around places and start tickets.
* [Releases](../design/releases.md) rewritten around one current build.

## Still open

Q24: does a container started without a job restore and bill like today's? A small test, when the connector is built.

## The owner's reaction, the same day

> "This seems like it will cost money. Just like CPU workers, can't we have GPU workers, responsible for receiving a processing request and running the job on Modal, with any management needed? I don't want any complicated logic on Modal; it should just receive and process. I don't want us wasting credit."

* **Agreed, and adopted.** → [0057](../decisions/0057-gpu-workers-on-our-side.md), which replaces [0054](../decisions/0054-containers-ask-for-work.md)
* **Our comparison.** In normal running both cost the same: a container starts, works, waits 5 s and is gone. The difference is what a mistake costs. With containers asking for work, a bug could keep one alive for up to an hour, about $1.30 each time. With one call per job, a mistake costs one job at most.
* **How progress gets out without the container contacting us:** Modal's built-in queue (F38).
* **The price we pay:** filling running containers first across accounts becomes a guess, so a wrong guess costs one cold start of about 7 s.
* **This raised a question for the owner:** one job or two per container (Q25).

## And the two points left open

* **The guess about running containers across accounts:** "log it, we can revisit it later". → [later](../later.md#engineering-choices-to-revisit)
* **One job or two per container:** "let's start with one, note it down so we can come back to it later". → [0058](../decisions/0058-one-job-per-gpu-container.md), and the same list in [later](../later.md#engineering-choices-to-revisit)

Both are recorded with what they cost, and with the sign that should bring them back. The other choices made "for now" in earlier discussions were gathered into the same list.
