# Decisions

*Summary page. Each file holds the reasons, the options we turned down, and what would change our mind.*

**Status:** `current`, `proposed`, `replaced by NNNN`, or `withdrawn`. Everything in the first three tables is `current`. "Current" means it is what we act on, not that it is closed: see [how to challenge something](../README.md#how-to-challenge-something).

"Owner" decisions are changed only by the owner. "Engineering" decisions can be changed by whoever does the engineering, with a written reason. New ones start from [template.md](template.md).

## Product and way of working

| # | decision | by | date | how sure |
|---|---|---|---|---|
| 0003 | [A new repository, and engine work moves there](0003-new-repository.md) | owner | 2026-12-12 | firm |
| 0013 | [The front end is not our concern; we return the result](0013-front-end-out-of-scope.md) | owner | 2026-12-21 | firm |
| 0014 | [Keep the social platform in mind, but don't design it yet](0014-social-platform-in-mind-only.md) | owner | 2026-12-21 | firm |
| 0015 | [Write everything down, in many linked files that stay open to challenge](0015-living-docs.md) | owner | 2026-12-21 | firm on the aim, likely on the layout |
| 0037 | [Stored files are not deleted automatically](0037-nothing-deleted-automatically.md) | owner | 2026-12-21 | firm |
| 0038 | [Processing takes a raw video or an audio file](0038-raw-video-or-audio.md) | owner | 2026-12-21 | firm |
| 0039 | [For now: everything between a request and its result, and nothing else](0039-focus-request-to-result.md) | owner | 2026-12-21 | firm |
| 0045 | [Everything has our own ID; names are the client's metadata](0045-our-own-ids.md) | owner | 2026-12-21 | firm |
| 0053 | [One repository for all services, with strict borders](0053-one-repository.md) | engineering | 2026-12-21 | likely |

## Running jobs

| # | decision | by | date | how sure |
|---|---|---|---|---|
| 0001 | [Queues are split by CPU and GPU, not by free and paid](0001-queues-by-mode.md) | owner | 2026-12-12 | firm |
| 0002 | [CPU jobs on our own servers, GPU jobs on Modal, several of each](0002-own-cpu-servers-modal-gpu.md) | owner | 2026-12-12 | firm |
| 0004 | [Two jobs at a time per CPU server and per GPU container](0004-two-jobs-at-a-time.md) | owner | 2026-12-13 | firm; for GPU containers see 0058 |
| 0005 | [Modal runs GPU mode only](0005-modal-gpu-only.md) | owner | 2026-12-14 | firm |
| 0006 | [An overwhelmed CPU queue may pass a little work to idle GPUs](0006-cpu-to-gpu-moves.md) | owner | 2026-12-14 | firm on the rule, likely on the details |
| 0007 | [No container is kept alive without work](0007-nothing-kept-warm.md) | owner | 2026-12-14 | firm |
| 0008 | [Extra work goes to a container that is already running](0008-use-running-containers-first.md) | owner | 2026-12-21 | firm on the rule, likely on the details |
| 0009 | [Audio that was processed before is not processed again](0009-never-process-twice.md) | owner | 2026-12-14 | firm |
| 0010 | [Every job shows its progress, its times, and whether it is stuck](0010-every-job-trackable.md) | owner | 2026-12-14 | firm |
| 0020 | [Users take turns](0020-take-turns-between-users.md) | engineering | 2026-12-14 | likely |
| 0021 | [Moved jobs run in their own containers](0021-moved-jobs-run-apart.md) | engineering | 2026-12-14 | likely |
| 0023 | [Recognise audio by two hashes](0023-two-hashes.md) | engineering | 2026-12-14 | firm |
| 0025 | [One list of events per job; each machine times its own steps](0025-events-timed-locally.md) | engineering | 2026-12-14 | likely |
| 0040 | [The caller says CPU or GPU with every request](0040-caller-chooses-the-mode.md) | owner | 2026-12-21 | firm |
| 0042 | [A caller can ask for progress, and is also told about changes](0042-ask-or-be-told.md) | engineering | 2026-12-21 | likely |
| 0044 | [Monitoring reads the job records; charts come from a ready-made tool](0044-monitor-from-job-records.md) | engineering | 2026-12-21 | likely |
| 0034 | [Products get our own result format, not the engine's file](0034-our-own-result-format.md) | engineering | 2026-12-21 | firm |
| 0049 | [Every server and every Modal account plugs in the same way](0049-workers-plug-in.md) | owner | 2026-12-21 | likely |
| 0051 | [The engine makes regular marks, used for progress, stopping and noticing a hang](0051-progress-marks.md) | engineering | 2026-12-21 | likely |
| 0057 | [GPU workers run on our side; Modal only processes](0057-gpu-workers-on-our-side.md) | owner | 2026-12-22 | firm |
| 0058 | [One job per GPU container, for now](0058-one-job-per-gpu-container.md) | owner | 2026-12-22 | firm for now; to be revisited |
| 0055 | [One placer hands out all jobs, one after another](0055-one-placer.md) | engineering | 2026-12-22 | likely; narrowed to processing jobs by 0059 |
| 0065 | [No lanes: fair turns between users are enough](0065-no-lanes.md) | owner | 2026-12-23 | firm |
| 0064 | [Every failed job is kept in one list and can be run again](0064-failed-jobs-kept-for-rerun.md) | owner (need), engineering (how) | 2026-12-23 | firm on the need |
| 0063 | [Three systems: quranp's requests service, the job system and the processor](0063-three-systems.md) | owner | 2026-12-23 | firm |
| 0062 | [When no worker of the chosen mode can work, the request fails with a clear error](0062-no-gpu-means-a-clear-failure.md) | owner | 2026-12-23 | firm |
| 0061 | [The job system keeps Postgres as its source of truth, built the proven way, with a broker only where a kind needs it](0061-job-system-storage-and-broker.md) | owner (concern, direction), engineering (how) | 2026-12-23 | likely |
| 0060 | [We build our own job system, reusable in other projects](0060-reusable-job-system.md) | owner (aim), engineering (how) | 2026-12-23 | firm on the aim, likely on the details |
| 0059 | [All background work is a job; processing is its special kind](0059-all-background-work-is-jobs.md) | owner (idea), engineering (how) | 2026-12-23 | firm on the idea, likely on the details |

## System and engine

| # | decision | by | date | how sure |
|---|---|---|---|---|
| 0011 | [The engine stays at version 0 until launch, and every result can be traced](0011-version-zero-traceable.md) | owner | 2026-12-14 | firm |
| 0012 | [Build the engine package cleanly instead of copying the experiment](0012-rebuild-engine-cleanly.md) | owner | 2026-12-14 | firm |
| 0016 | [Each part knows only about the parts below it](0016-knowledge-points-one-way.md) | engineering | 2026-12-14 | firm |
| 0017 | [One Postgres database holds the jobs and the queues](0017-postgres-for-jobs-and-queues.md) | engineering | 2026-12-14 | likely |
| 0024 | [Record the exact build, and version processing and translation separately](0024-build-and-two-versions.md) | engineering | 2026-12-14 | likely |
| 0026 | [Move the engine in three checked steps](0026-move-engine-in-steps.md) | engineering | 2026-12-14 | firm |
| 0043 | [FastAPI for the requests service](0043-fastapi-thin-layer.md) | engineering | 2026-12-21 | likely |
| 0046 | [There are two pieces of work: processing, and the translation from a source](0046-two-pieces-of-work.md) | owner | 2026-12-21 | firm |
| 0047 | [Modular services, each in the language that suits it](0047-modular-services.md) | owner | 2026-12-21 | firm |
| 0050 | [All models behind one small interface](0050-one-interface-to-the-models.md) | engineering | 2026-12-21 | likely |
| 0052 | [The engine keeps a handful of settings](0052-few-engine-settings.md) | engineering | 2026-12-21 | likely |
| 0056 | [One current engine build; switching is one setting](0056-one-current-build.md) | engineering | 2026-12-22 | likely |

## Replaced

| # | was | replaced by |
|---|---|---|
| 0019 | [People who are waiting go before background work](0019-two-lanes.md) | [0065](0065-no-lanes.md) |
| 0048 | [Four services: requests, files, jobs, translations](0048-four-services.md) | [0063](0063-three-systems.md) |
| 0054 | [GPU containers ask for work themselves; connectors only start them](0054-containers-ask-for-work.md) | [0057](0057-gpu-workers-on-our-side.md) |
| 0018 | [CPU servers ask for work; GPU jobs are sent](0018-nodes-ask-gpu-is-sent.md) | [0049](0049-workers-plug-in.md) |
| 0022 | [Split the engine into an expensive half and a cheap half](0022-analyse-then-caption.md) | [0046](0046-two-pieces-of-work.md) |
| 0027 | [Python for the control part and the machines; data formats described in JSON Schema](0027-python-and-json-contracts.md) | [0047](0047-modular-services.md) |
| 0041 | [The processing system stands alone, with its own interface](0041-processing-stands-alone.md) | [0047](0047-modular-services.md) |
| 0028 | [The backend and the control part start as one program](0028-one-program-clear-borders.md) | [0041](0041-processing-stands-alone.md) |
| 0033 | [Files go straight to storage, and are deleted once the audio is extracted](0033-files-go-straight-to-storage.md) | [0037](0037-nothing-deleted-automatically.md) |
| 0035 | [Apps ask for progress; notifications are only a hint](0035-apps-ask-notifications-hint.md) | [0042](0042-ask-or-be-told.md) |

## Proposed and set aside

Numbers 0029 to 0032 and 0036 were proposals about a business backend: Django, guest accounts, an allowance in minutes, a function choosing the mode, and daily spending limits. The owner set them aside the same day ([0039](0039-focus-request-to-result.md)). The ideas are in [later](../later.md), and the numbers are not used again.

## Withdrawn before they were ever used

These were in the first draft (2026-12-14) and are gone. The story is in [the discussion of 2026-12-21](../discussions/2026-12-21-scope-and-docs.md).

| idea | why it went |
|---|---|
| the design counts on a phone sending only audio and burning in the captions | front end, not ours (0013); we take video or audio (0038) |
| captions for viewers through a CDN and a render service | belongs to the social platform (0014) |
| giving CPU work to warm containers just to fill them | replaced by the owner's stricter rule (0006) |
