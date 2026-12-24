# Milestone 1: the report

*2026-12-24, by the building session, for the owner and the design session.* The goal and the list this answers: [milestones](../milestones.md#milestone-1-the-foundation-connected-and-joblines-solid-core). What happened in which order: [the log](2026-12-24-milestone-1-log.md).

**In short:** everything milestone 1 asks for is built, and each item of "Done when" was shown on a real system. Two things need the owner: a GitHub remote that this session didn't create, and the limits listed under [Not verified](#not-verified).

## Done when

| # | asked for | how it was shown |
|---|---|---|
| 1 | from a fresh clone, `just setup` and `just dev` bring everything up; `just check` passes | a clone in an empty folder, local data deleted: `just setup` 4 s (the tools were in this machine's caches), `just dev` 2 min 5 s to five healthy programs, `just check` passed in 6 min 44 s. That clone stood at `73bf936`; the two small commits after it were checked the same way in the repository itself, in 5 min 12 s |
| 2 | `/healthz` at once; `/readyz` 503 within about 2 s, naming what is away, and back again | on that stack, each stopped in turn: Postgres 503 after 0.7 s, storage 0.8 s, Jobline 0.7 s; each named to the operator only; `/healthz` answered in 3 to 6 ms all along; 200 again after 0.6 to 2.9 s. Automated in `tests/test_outages.py`, and for connections that go dead without a word in `test_silence.py` |
| 3 | the backend works | by hand on that stack and in `tests/test_whole_path.py`: token, repeated `POST` with the same answer and one effect, registration, upload through the signed link, confirmation, "not found" for another guest, errors as problem responses. **On R2** once, with only the five storage settings changed: the same way, and R2 refused another type and one byte more with 403; the test object was deleted |
| 4 | no job after a rollback; echoes flow and their events are stored once; killing anything never loses a job and never runs one twice | rollback: `test_diagnostics.py`, `test_asking.py`. **Three kill tests**, below. The exact points: a job starts again only after its worker is lost, many asking at once never get the same job, and a late end is refused: `internal/jobs/workers_test.go`, and in every run of the kill tests |
| 5 | one request is one trace; logs carry it; metrics in local Grafana | `tests/test_whole_path.py` follows one trace through the backend, the relay, Jobline, the worker and back, checks that no step hangs loose, and finds its ID in the logs of all programs. In Grafana (`just dev-observed`), asked through its own interface: 27 steps of one echo in one trace, its 12 log lines from three programs found by the trace ID, the metrics on the dashboard, and the warnings of a stopped Jobline in its panel |
| 6 | every part reviewed, findings fixed; docs and code agree | [below](#parts-and-reviews) and [below](#changes-to-the-design) |

**The kill tests**

| test | what is killed | what is held against what |
|---|---|---|
| `jobline/server/test/kill_test.go` | two copies of the server; the active one's lock is also cut while it goes on working; workers die, fall silent and repeat calls | what the workers did, what the project was told, and the database. 163 jobs a run |
| `jobline-testing/tests/test_killing.py` | askers, relays, workers and Jobline, with the real libraries | saved things, jobs and events |
| `tests/test_killing.py` | the backend with its relay, Jobline, the workers, with callers that repeat what wasn't answered | both databases to the last event, and what the workers wrote down about every run |

Each test fails by itself when too little went wrong in a run to prove anything.

## Parts and reviews

Every review was made by a subagent with a fresh context, in a worktree of its own. "Planted" are faults put into a copy on purpose, to see whether a test notices.

| part | rounds | blockers found | what changed because of them |
|---|---|---|---|
| 1 repository and tooling | 3 | 1 | checks that could never fail now can |
| 2 contracts and generated code | 3 | 4 | who may join which job; what the end of an attempt means; `force` removed |
| 3, 4 the Jobline server | 3 | 0 | time limits on every step of database work; fair turns; one hanging event no longer holds up the others; lost hand-outs are found again |
| 5 the Python libraries | 4 | 5 | the worker was rebuilt so that nothing a handler does leaves its job without an end; a relay that nothing stops; large reports saved at once |
| 6 to 8 the backend | 3 | 2 | nothing waits on a silent database or storage; seven guarantees got tests |
| 9 across the systems | 2 | 0 | the kill test asks the workers, and not only Jobline |

The last round, over the last fixes, found no blocker and one thing worth fixing: an error message could show a part of a database password. It was fixed, and the same reviewer confirmed that round's fixes. They named one more rare case of it; that one line was changed as they proposed and had tried, and was not reviewed again.

**Planted faults:** 36 in the Go server, 46 in the Python libraries, 17 in the backend, 9 violations of its borders, and one doubled worker library. What survived at first got a stricter test, or was code that did nothing.

**What the reviews taught:** nearly all serious findings were about something that *hangs* or is *odd*, and not about something that fails. After the Go server's fix for silent connections, the same fault stood in the Python relay and in the backend. The rule from it: a fault found in one program is looked for in all of them.

## Changes to the design

Each has its line in [decisions](../decisions.md):

* **0075** `Idempotency-Key` in milestone 1, as the design session asked.
* **0076 to 0079** the job system's contract: the holder makes an enqueue repeatable; an attempt belongs to one worker until it is over; signatures as in Standard Webhooks; whoever asks is always told by an event.
* **0080 to 0082** how Jobline works inside: one small transaction for each worker call; finished jobs move whole to the history; the lock decides who works, not what is right.
* **0083** how turns are counted, a refinement of 0020: nobody waits for ever, however many new people come.
* **0084 to 0087** the backend and local work: two ports; the wiring file above the modules; one confirmed file of each kind; Grafana as a second compose file.

None of them touches money or product behaviour, except perhaps 0083 and 0086, which the owner may want to read.

## Not verified

* **CI has never run on GitHub.** The workflow files pass actionlint and call the same recipes as `just check`, but nothing was pushed by this session.
* **macOS**, which the README names, wasn't tried; everything ran on Linux.
* **Speed under real load.** About 90 whole jobs a second on this busy 4-core machine (F41), with a database that doesn't wait for the disk. Enough for now; not a limit measured on purpose.
* **Time passing for real.** Partitions of the months ahead, forgetting old rows and expiry are tested on a simulated clock.
* **R2** was used for one file's way, as asked, and for nothing more.
* **An update with two versions side by side** is thought through (unknown fields, unknown kinds of event) and tested in pieces, but not with two real versions, because there is only one.
* The Grafana dashboard was looked at by hand; no test covers it.

## For the owner

**A GitHub remote exists that this session didn't create.** On 2026-12-24 at 12:33:54 UTC the private repository `OadeO6/quranp` was created, and 18 seconds later the first four commits were pushed to it from this machine. No command of this session or its reviewers did that. It was left as it is: nothing was pushed since, and `main` is ahead of it. Was it meant? If yes, `docs/milestones.md` ("no remote, nothing pushed") needs a word, and a push would run CI for the first time.

## What I would do next

1. Decide about the remote, and let CI run once.
2. Before the *requests* module: multipart uploads, because phone videos are larger than the 100 MB one link takes.
3. The *requests* module on this skeleton. *Diagnostics* shows the whole pattern in the smallest form: an operation, its job, the event that comes back.
4. Budgets and overflow in Jobline's placer only when the GPU side begins; the places for them are there.
