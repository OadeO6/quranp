# quranp: what we are building

**This folder is the main source of truth.** It says what we build now, in as few words as will do. [`../origin-docs/`](../origin-docs/README.md) is still a source of truth too: it holds the full record behind these pages, with every decision's reasons and rejected options, the research with its sources, and the discussions by date. Where the two disagree, **this folder wins**.

[Milestone 1](milestones.md#milestone-1-the-foundation-connected-and-joblines-solid-core), the foundation and Jobline's core, is being built. Everything beyond it is still design.

**This design is a deliberate, evolving baseline** ([0074](decisions.md#scope-and-way-of-working)). It is our best current plan, not a cage: when building shows a better way, the plan changes, so that it never forces a worse result. Any *justifiable* change is welcome; what makes a change justifiable is in [how these docs are kept](#how-these-docs-are-kept).

## What it is

A system that takes a video or audio file, finds the Quran recitation in it, and returns timed captions with a translation. A caller says "process this file on CPU" or "on GPU", follows the progress, and gets the result.

* **The requests service is our main backend for now.** The front end, and later outside clients, talk to it directly; the business logic (accounts, plans, payments) will be added to it, and split out only if building the full app shows the need ([0067](decisions.md#the-three-systems)).
* **Files go straight from the front end to object storage** through a signed link; small files may also go through the API ([requests](requests.md#uploads)).
* **The first product on top** is a simple auto-caption mobile app with little traffic. A social platform for Quran videos may follow. We keep it in mind but don't design for it ([not-now](not-now.md#social-platform)).
* **The engine** that does the listening already works, in `~/quran_exp/engine1-fork`. It grew out of experiments. We carry its core over carefully and rebuild everything around it ([engine](engine.md)).

## In scope now, and not

| in scope | not now |
|---|---|
| everything between a request and its result: taking the request, the files, queues, running the engine on our CPU servers and on Modal, progress, records, monitoring, the result | accounts, plans, payments, spending limits, who gets CPU or GPU ([not-now](not-now.md)) |
| packaging the engine so it can serve real users | the front end, including putting captions into a video |
| our own job system, reusable by other projects | designing the social platform |

## Read in this order

| file | what it holds |
|---|---|
| [architecture](architecture.md) | the three systems, the way from request to result, how they talk |
| [repository](repository.md) | the folders, the tools and technologies, the conventions |
| [glossary](glossary.md) | the words we use, and the ones we avoid |
| [requests](requests.md) | the requests service: files, audio, reuse, translations, failed requests and reruns |
| [job-system](job-system.md) | **Jobline**, our reusable job system |
| [queues](queues.md) | how quranp uses it: kinds of job, CPU and GPU queues, turns, placing, moves, time limits, tries |
| [processor](processor.md) | CPU nodes, GPU workers and Modal, releasing a new engine build |
| [engine](engine.md) | the engine package: its two calls, progress marks, settings, versions, and how it moves |
| [consistency](consistency.md) | writing to two places without them disagreeing |
| [operations](operations.md) | hosting, access and secrets, monitoring, failures, testing |
| [facts](facts.md) | measured and published numbers (F1, F2, …) and cost estimates |
| [decisions](decisions.md) | every decision in force, with its reason |
| [work-plan](work-plan.md) | every chunk of work, and the checks that say each is done (no order) |
| [milestones](milestones.md) | goals that can be seen working, and the slices of chunks that reach them; milestone 1 first |
| [not-now](not-now.md) | what comes later, choices to revisit, risks, what is left to measure |
| `contracts/` | what code is built against: [API](contracts/api.md), [result](contracts/result.md), [states and events](contracts/events.md), [job system API](contracts/job-system-api.md), [worker protocol](contracts/worker-protocol.md), [data](contracts/data.md), [settings](contracts/settings.md) |
| [diagrams/](diagrams/overview.png) | the overview picture from the design board (the text wins) |

## The ideas that shape everything

* **The caller chooses CPU or GPU.** The system never switches by itself, except for the owner's small CPU-to-GPU moves.
* **Asking twice is always safe.** The same question gives the same job, never a second one.
* **Never do the expensive work twice.** A result is reused for the same audio, whoever asks.
* **No paying for idle time.** Nothing on Modal runs without a job.
* **Each part knows only what is below it.** The engine doesn't know Modal exists; the job system doesn't know the Quran exists.
* **The engine's accuracy is the most valuable thing we have.** Nothing obviously wrong or misleading may reach a user.

## The work

Every chunk that has to be built, set up, measured or checked, with the checks that say each is done: [work-plan](work-plan.md). It has no order; which chunks to start with is chosen separately.

## How these docs are kept

**Changing the plan.** A change is justifiable when:

* **it rests on something real:** a measurement, a failing test, a limit found in a library or a provider, a simpler way discovered while building, or a cost we hadn't seen;
* **it is written down:** what changes, why, what it replaces, what it costs, and what would bring the old way back;
* **code, docs and a line in [decisions](decisions.md) change together**, so the docs never fall behind the code and nothing drifts unnoticed;
* **it goes to the right person:** engineering changes engineering decisions; anything about money, product behaviour or risk goes to the owner.

Taste, habit or convenience alone don't justify a change, and neither does code that quietly differs from the docs.


1. **Each fact has one home** here. Other pages link to it instead of repeating it. Numbers live in [facts](facts.md), settings in [contracts/settings](contracts/settings.md), reasons in [decisions](decisions.md).
2. **A change edits the page that holds the fact**, plus one line in [decisions](decisions.md) when something was decided.
3. **A decision gets a full write-up** in `decisions/NNNN-….md` only when it is hard to reverse and would surprise a reader. Otherwise its line is enough. The next free number is named at the top of [decisions](decisions.md).
4. **Dated notes** of discussions go in `notes/`. They are a record, not the truth: the topic pages win.
5. **`origin-docs/` is not edited any more.** It stays as it was on 2026-12-23.
6. **After a change, run `python3 docs/check.py`.** It checks links and anchors (into `origin-docs/` too), that every decision in force in the origin is in [decisions](decisions.md), that fact and measurement IDs exist, and that words we no longer use haven't crept back.
7. **Anything can be challenged** with an argument or a number, and **a rule may be broken** when the exception and its reason are written in [decisions](decisions.md).
8. **Nothing is scaffolded ahead of need:** a folder, module or abstraction appears when its first real use does. Owner decisions are changed only by the owner; engineering decisions by whoever does the engineering, with a written reason.
