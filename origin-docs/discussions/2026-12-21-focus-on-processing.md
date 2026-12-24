# 2026-12-21: focus on the way from request to result

The owner's reaction to [the proposal for the backend](2026-12-21-the-backend.md).

## What the owner said

* **Files are not deleted automatically.** → [0037](../decisions/0037-nothing-deleted-automatically.md)
* **Three kinds of file per video** can end up in storage: the raw video, the extracted audio, and, if possible, the video without audio. The client app is planned to separate them. What concerns this project is a raw video or an audio file. → [0038](../decisions/0038-raw-video-or-audio.md)
* **Choosing CPU or GPU** is ordinary business logic. The system only has to let the caller specify it. → [0040](../decisions/0040-caller-chooses-the-mode.md)
* **Daily spending limits, payments, free minutes:** not the focus now. Payments will of course come, but "we are not planning to build the whole project in one shot". → [0039](../decisions/0039-focus-request-to-result.md)
* **The focus:** a solid backend, processing infrastructure and orchestration, so that we can ask for a video to be processed and get the result, with progress, records and monitoring, while keeping future use in mind.
* **Translations:** there is already a default source, and it is about sources more than languages.

## What we got wrong

The proposal had moved on to plans, limits and pricing, which nobody had asked for. That was the second time the design drifted beyond its scope, after the front end and the social platform. The scope is now written at the top of [product and scope](../context/product-and-scope.md).

## What we considered

* **Does audio separated by the client give the same captions as the video?** We tested it on 34 real videos. Copied into an `.m4a` it was bit-for-bit the same sound every time. A bare `.aac` file was late in 18 of them, by up to 161 ms, and re-encoded audio counts as different audio (F29). → [files](../design/files.md)
* **How does a job survive a crash at any moment?** We went through every step. The awkward one is a crash between calling Modal and saving the call's number; the container now checks in before it starts expensive work. → [orchestration](../design/orchestration.md)
* **One program with the business backend, or separate?** Separate, now that the other half isn't being designed. → [0041](../decisions/0041-processing-stands-alone.md)
* **Django or FastAPI?** Django had been suggested for its accounts and admin pages. Without those, a thin FastAPI layer is enough. → [0043](../decisions/0043-fastapi-thin-layer.md)
* **Monitoring:** read the records we already keep, and don't build a second system. The share of doubtful results per engine version is watched too, because a bad engine release causes no errors. → [monitoring](../design/monitoring.md)

## What came out of it

* New pages: orchestration, files, processing-interface, monitoring, hosting; draft specs for the interface and the data.
* The business ideas moved to [later](../later.md).
* Most open questions for the owner are answered or set aside. Three are left: [open questions](../open-questions.md).
