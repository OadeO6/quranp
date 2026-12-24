# 2026-12-24: handover of milestone 1 to the building session

The owner asked the design session to hand [milestone 1](../milestones.md#milestone-1-the-foundation-connected-and-joblines-solid-core) to a fresh Claude Code session, with these words: "i want top notch quality ... staff engineer quality work and solid code", "always use an isolated subagent to review each part of his work before considering that part done, and always backtrack whenever necessary to achieve higher quality of work and code". When the work is reported done, the design session reviews it before anyone calls milestone 1 done.

This page is the brief for the building session.

## 1. What you are building

Milestone 1 exactly as written in [milestones](../milestones.md#milestone-1-the-foundation-connected-and-joblines-solid-core): the foundation connected, the backend skeleton with every abstraction in place, two health endpoints, the groundwork for logs, metrics and traces, and Jobline's core. Read its "Done when" list first: that is what you will be judged on.

## 2. Read before writing code

In `~/quranp/docs/` (the main source of truth):

1. [README](../README.md): what the product is, the principles, **how the docs are kept and how a justified change is made** (decision 0074).
2. [architecture](../architecture.md), [glossary](../glossary.md).
3. [repository](../repository.md): the layout, the tools, the contracts, **where we abstract and where we don't**, **the database-access rules**. This is your blueprint.
4. [job-system](../job-system.md) and [queues](../queues.md): Jobline.
5. [consistency](../consistency.md): the four rules; transactional enqueue.
6. [requests](../requests.md): who is calling, uploads, the backend's stack.
7. [operations](../operations.md): monitoring, access and secrets, testing.
8. [contracts/](../contracts/api.md): the API, the job system API, the worker protocol, data, settings.
9. [decisions](../decisions.md): every decision in force, with its reason.
10. [the storage check](2026-12-24-storage-compatibility.md): R2 and SeaweedFS, measured.

`~/quranp/origin-docs/` is the older full record: background only, never edited.

## 3. The quality bar

Staff-engineer quality: the code a careful senior team would be glad to build the next two years on.

* **Correct first.** The guarantees (no lost job, nothing run twice, safe repeats, privacy between guests, one transaction per operation) are proven by tests that would fail if the guarantee broke. A test that can't fail proves nothing.
* **The design's shape, exactly.** Module borders, the four parts of a module, the unit of work, the stores that never commit, the adapters at the borders, the wiring file. No shortcuts across a border, no generic base classes, no abstraction without a reason ([repository](../repository.md#where-we-abstract-and-where-we-dont)).
* **Typed and checked.** mypy strict on our Python, golangci-lint on Go, no ignored errors without a written reason.
* **Clear code.** Small functions with names that say what they do; comments only where the why isn't obvious; no dead code, no commented-out code, no TODOs left without a decision line or an entry in the docs.
* **Real verification.** Run the stack, call the endpoints, stop the database and watch `/readyz`, kill the processes and check the jobs. Never call something done from reasoning alone. Say plainly what was not verified.
* **Small, coherent commits** with clear messages.

## 4. How you work

Work in **parts**. A suggested split (change it if you find a better one, and say why):

1. Repository, tooling, `justfile`, `dev/` services, CI files.
2. Contracts and code generation (Jobline's OpenAPI, Go and Python generation, drift checks).
3. Jobline: storage layout and migrations, server core, the lock, the client API.
4. Jobline: the worker API, long polling, leases and attempts, timers, the placer, events out.
5. Jobline's Python libraries: the client (transactional enqueue, outbox, relay) and the worker library; the pretend worker.
6. Backend platform: settings, wiring, errors, IDs, clock, the caller and authentication, the unit of work, the storage adapter, the Jobline client, logging, tracing, metrics, both health endpoints.
7. Backend modules: guests and files.
8. The `echo` path end to end, and job events back into the backend.
9. Cross-system tests in `tests/` (the whole path, kill tests), and local observability (one request as one trace).
10. Docs and `AGENTS.md` brought in line with what was built.

For **every** part:

1. **Build it, with its tests.**
2. **Verify it for real.**
3. **Have it reviewed by an isolated subagent** with a fresh context. Give the reviewer the part's scope, the relevant docs pages and the diff, and ask for a staff-level review of correctness, the guarantees, the design's borders and abstractions, tests that can really fail, error handling, concurrency, security and readability. Tell it to report only real, specific findings.
4. **Fix every real finding**, then **review again** until the reviewer finds nothing that matters. If you judge a finding wrong, write down why.
5. **Only then is the part done.** Log it in `docs/notes/2026-12-24-milestone-1-log.md`: what was built, how it was verified, the review rounds and what they found.

**Backtrack whenever it gives a better result.** If a later part shows that an earlier part's design is wrong or weaker than it should be, go back and fix it properly instead of working around it, and re-review what you changed. Quality matters more than speed.

**Docs and code stay in step** (decision 0074). When building shows a better way than the docs say, change the code, the docs and add a line in [decisions](../decisions.md) in the same commit, with the reason. Run `python3 docs/check.py` after every docs change. Never let the code quietly differ from the docs.

## 5. Rules you must follow

* **Scope:** only milestone 1. No engine code, no GPU or Modal, no *requests* or *translations* modules, nothing exposed to the internet.
* **Git:** run `git init` in `~/quranp` (local only). Commit with explicit paths; never `git add -A` or `git add .`; never `git clean`. **Never push, never add a remote, never create a GitHub repository**: those are the owner's calls. `.gitignore` covers `.env`, caches, local data and build output.
* **Secrets:** `~/.env.r2` holds Cloudflare R2 credentials. Never print, copy or commit them. Use them only for the one R2 compatibility run of the files module, through the five storage settings, against the bucket `quranp-dev`, with as few requests as possible, cleaning up your test objects. Development keys for SeaweedFS are not secrets and live in `dev/`.
* **Other folders:** don't read or touch `~/projectq`, `~/qreel` or other projects. Don't read the sibling folders of the engine under `~/quran_exp` (`newc*`, `engine1`, `new_*`). This milestone doesn't need the engine at all.
* **Processes:** never `pkill -f` or `pgrep -f` a pattern that appears in your own command line; stop processes by their ID. Never run `find` over `/home/ubuntu` (a network drive is mounted there and hangs it). Bind local services to `127.0.0.1`. Stop the containers you start when you no longer need them.
* **Decisions:** technical calls are yours, made deliberately and written down with their reasons. Questions about money, product behaviour or risk go to the owner.

## 6. When you finish

Write `docs/notes/2026-12-24-milestone-1-report.md`:

* each item of "Done when" with how it was shown (the command, the test, the output);
* every part, its review rounds and what changed because of them;
* every change to the design, with its decision line;
* what was not verified, and why;
* what you would do next.

Then stop and say that milestone 1 is ready for review. The design session will review the work before it is called done.
