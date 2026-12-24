# 2026-12-21: scope, how the docs work, and corrections

## What the owner said

* **Docs:** not giant files. Several files, some of them summaries that combine details from others; small things can share a file, others need their own. Document all discussions, considerations, specifications and facts. The docs are our current take, not an absolute specification, and others should challenge them when needed, "to avoid stiff designs that could hurt us". → [0015](../decisions/0015-living-docs.md)
* **Running containers:** sending extra work to a container that is already running makes sense. → [0008](../decisions/0008-use-running-containers-first.md)
* **Front end:** burning captions into a video is the front end's responsibility. We are not touching it; we provide the result. → [0013](../decisions/0013-front-end-out-of-scope.md)
* **Social platform:** focus on the backend and the processing infrastructure. Don't design the platform yet; keep it in mind so that it influences our decisions. → [0014](../decisions/0014-social-platform-in-mind-only.md)
* **Decisions** and their reasons should be recorded.
* **`~/projectq`** has nothing to do with this project. Whoever works here stays away from it.

## What we corrected

Re-reading the first draft against the engine's code and Modal's own pages turned up mistakes of ours:

| the first draft said | what is true |
|---|---|
| caption breaks can already be rebuilt without the audio, in milliseconds | today's code reads the audio again for them (F15). Changing the translation does work without audio (F14). The split needs a code change, and the time was never measured |
| sending work to running containers needs nothing from us | true inside one Modal account, not between accounts. The scheduler has to do that part |
| jobs may move when no GPU job is *waiting* | the owner had said the containers should be *idle*. Now: none waiting or running |
| the 20-minute limit refills steadily | that could let nearly 40 minutes through in one hour. Now: at most 20 in the last 60 minutes |
| sharing a container slows a job by about 40 % | two test runs give 17 % and 39 %; it needs a direct measurement (M6) |
| our GPU container costs $1.42 an hour | Modal's page now adds up to about $1.31 (F21) |

We also learned that one Starter account allows 10 GPUs at once. That weakens "more GPUs" as a reason for several accounts, and is entered as a challenge in [open questions](../open-questions.md).

## What came out of it

* The docs were rebuilt in their present form.
* Everything about viewers, CDN delivery and the phone's behaviour was taken out of the design. The platform ideas are kept in one short list in [social-platform-in-mind](../context/social-platform-in-mind.md).

## Still open

The backend itself hasn't been discussed (Q1). It looks like the natural next topic.
