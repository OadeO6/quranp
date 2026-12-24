# Keeping the social platform in mind

We are **not** designing the social platform ([decision 0014](../decisions/0014-social-platform-in-mind-only.md)). This page only lists how knowing about it changes what we do now, so that today's choices don't block it.

| what we know about the platform | what we do about it now |
|---|---|
| every posted video is processed | queues, nodes and accounts can be added without changing the design |
| many people watch each video | a result is stored once and never changes, so it can be handed out any number of times without touching the processing system |
| viewers speak many languages | the language is chosen after the expensive work, so another language does not mean listening to the audio again |
| the same recitations will be posted again and again | results are reused by audio, not by user or by product |
| many videos may contain no recitation | an early exit is on the list of engine ideas ([engine-speed-ideas](../design/engine-speed-ideas.md)) |
| it is a second product | the backend does not assume that the mobile app is its only caller |

## Ideas set aside

These came up on 2026-12-14 and were removed from the design on 2026-12-21, because they belong to the platform. They are kept here only so nobody has to think of them again. None is a decision.

* Serving captions to viewers through a CDN, with a compact format for phones.
* Preparing the most common languages at publishing time and building others on first request.
* Recognising the same recitation after it has been re-encoded or trimmed.
