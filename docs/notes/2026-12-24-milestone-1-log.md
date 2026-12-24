# 2026-12-24: building milestone 1, the log

Kept by the building session as it goes, one section per part: what was built, how it was verified, what each review round found. The brief is [the handover](2026-12-24-milestone-1-handover.md); the goal is [milestone 1](../milestones.md#milestone-1-the-foundation-connected-and-joblines-solid-core).

**How a part gets done:** built with its tests, verified for real, then reviewed by a subagent with a fresh context in a worktree of its own, again and again until nothing that matters is left.

## Agreed with the design session before the start

* "Never runs one twice" means: a job starts again only after its worker is declared lost; many workers asking at once never get the same job; an attempt declared lost can't report or finish; one result counts and one event is stored.
* `Idempotency-Key` joins the milestone ([0075](../decisions.md#the-three-systems)).
* Every tool's version is pinned in the repository.
* The trace context is stored in the outbox row with the job and carried across every hop.

## Part 1: repository, tooling, local services

**Built:** the git repository; the uv workspace with pinned tools; Go tools in `go.mod` files of their own; the `justfile`; `dev/compose.yml` with Postgres (a role and a database per system) and SeaweedFS with authentication; the border check; the docs check as a gate; pre-commit; the first CI workflow; `README.md` and `AGENTS.md`.

**Verified:** `just dev` from nothing and again on a running stack; each role is refused by the other's database; storage refuses unsigned and wrongly signed calls; a failing bucket step, another `just`, a missing Docker, a broken Go module and a stale lock file each stop with an error; planted faults (a border leak, a broken link, a bad workflow, a type error) each fail `just check`.

**Review 1** (1 blocker, 5 should fix, 4 minor, all fixed):

* The docs check printed its problems and exited 0, so nothing could ever fail on it.
* `just dev` didn't wait for the storage bucket or notice when creating it failed.
* The `Idempotency-Key` contract left out the guest who has no identity yet, tokens kept readable, dead upload links, a lifetime and the transaction. It is now written out in full ([asking twice](../contracts/api.md#asking-twice)).
* The border check missed file names, links and several ways of writing a path; its exit code was untested.
* `just check` quietly resolved `uv.lock` again where CI refuses.

**Review 2** (no blocker, 2 should fix, 1 minor, all fixed): `just setup` said it was ready when a Go tool couldn't be had, because bash ignores a failing command in the head of a `for` loop; the border check missed `.parent.parent` and a closing `..`.

**Review 3:** nothing that matters is left. **Part 1 is done.**

## Part 2: Jobline's contracts and code generation

**Built:** OpenAPI 3.1 for the clients' and the workers' side, a JSON Schema for the configuration, example messages that both languages must accept or refuse, `codegen.sh`, and a check that copies `jobline/` to an empty folder, generates the code again and tests it there. oapi-codegen 2.9.0 copes with OpenAPI 3.1; ogen wasn't needed.

**Verified:** planted drift, a message without an example, an undeclared Python dependency and a cut-off description each fail the check.

**Review 1** (3 blockers, 16 should fix, 8 minor). The blockers were sentences in the contract that lose jobs or run them twice: joining a job that is being stopped, `force` against repeated calls, and joining a job that expires. From it came decisions [0076, 0077 and 0079](../decisions.md#the-job-system), the table of what an attempt's end means, and the end of `force`.

**Review 2** (1 blocker, 6 should fix, 8 minor, all fixed): a late repeat of an enqueue could join somebody else's job; a session that said `bye` still got work; two overlapping asks could get more jobs than slots; the message rules, the meaning of each refusal and the size limit were missing.

## Parts 3 and 4: the Jobline server

Built together, because the client's and the worker's side change the same rows; reviewed apart.

**Built:** the Postgres layout; the rules of a job's life as plain functions; one transaction for each operation, with the event that reports it; the lock with its spare; direct claims and the placer; open asks woken in memory; the timers; signed events; keys, health, metrics, logs and traces; the program and its image.

**Verified**

* The rules line by line against the contract's table, on a simulated clock.
* The real program against a real Postgres: a database that stops, and one that falls silent without closing anything; a spare that takes over with a job running.
* The kill test: two copies killed or cut off from their lock at random, workers that die, fall silent and repeat calls. 160 jobs in each run: every one done once, told once, and never two attempts at a time.
* **The tests themselves:** 29 faults were planted one at a time in a copy, such as a claim without its row lock or a lock that isn't one. 26 were caught at once. Two showed gaps and got tests of their own: an old attempt of the same worker, and a read that isn't one moment in time. The last, lost answers not being given again, is caught by the dispatcher's test and not by the kill test, which is right: the job is late then, not lost.
* About 90 whole jobs a second on this machine while it was busy (F41).

**Review of part 3** (no blocker, 6 should fix, 6 minor, all fixed): some broken messages got a 500 or a dropped connection; a database that falls silent held calls and the shutdown for ever; a release could miss a job that was being rerun; a result reused often grew with every holder.

**Review of part 4** (no blocker, 10 should fix, 3 minor, all fixed): a worker of several pools only got jobs of the first; a copy that lost the lock kept its open asks; turns could starve somebody who came back ([0083](../decisions.md#queues-and-placing)); one hanging event delayed all others; the kill test didn't lose answers and didn't cut the lock; the signature was only tested against itself.

**Review 3, of all fixes to parts 2 to 4** (no blocker, 3 should fix, 5 minor, all fixed). Found by silencing one single database connection: a loop waited on it for ever while `/readyz` said all was well. Now every step of work with the database has a time limit. Also: a hand-out whose answer was lost could give more jobs than slots, and a worker of several pools was served unevenly.

## Part 5: Jobline's Python libraries

**Built:** `jobline-client` (`enqueue` inside one's own transaction, the relay, the API, the event check, SQLAlchemy), `jobline-worker` (a worker is one function), `jobline-testing` (a pretend worker that misbehaves on request, and a real Jobline for tests).

**Verified:** against a real Jobline and Postgres; a kill test with askers, relays, workers and Jobline as processes; and a scripted Jobline in memory for what a real one rarely does. 20 planted faults: 19 are caught, and the last one changes nothing, because a second check covers it.

**Review 1** (4 blockers, 11 should fix, 6 minor, all fixed). The blockers had one pattern: one bad value stopped everything. A progress mark with a NUL character ended the worker and all its jobs; a broken file name in a result left its job hanging; one odd row stopped the relay for good. The cause was that one task both talked to Jobline and ran the handler. The worker was **rebuilt**: every attempt has a task of ours that always speaks to its end, and one for the handler, the only thing a stop cancels.

Found on the way by its new tests: a worker asked without a pause when Jobline answered at once with nothing.

**Review 2** (1 blocker, 3 should fix, 6 minor, all fixed). The blocker: a report with thousands of marks, as after an outage, took the server longer than a step may take, so it was refused and repeated for ever, and with it the signs of life. Marks are now saved in one statement, and the library sends 500 at most in one report. Also: a handler's left-over thread could keep its attempt from ending, `sys.exit` in a handler ended the worker, and a deeply nested input blocked every worker it was offered to. 17 more planted faults: 16 caught, and the last one showed a check that stood twice in the code.

**Review 3** (no blocker, 2 should fix, 5 minor, all fixed). The first was new, and mine: the check of how deep a result is nested ran before the result was written, and never ended for one that refers to itself. A whole number of thousands of digits could still block every worker, so numbers have a limit in the contract too. Seven faults planted afterwards are all caught.

## Parts 6 to 8: the backend

Built together, because the first module already needs the whole platform and shows whether its shape is right.

**Built:** the platform (settings, wiring, the unit of work with `tx.enqueue`, storage, the clock, IDs, typed errors, the caller, safe repeats, health, logs, traces, metrics); the modules *guests*, *files* and *diagnostics* (the echo); the public API with its committed description; a second port for Jobline's events and the metrics ([0084](../decisions.md#the-three-systems)); migrations; the program and its image; `just dev` with the backend and a pretend worker; a CI workflow.

**Changed on the way:** the wiring file stands above the modules ([0085](../decisions.md#the-three-systems)); one confirmed file of each kind for a video, and the content's tag kept ([0086](../decisions.md#the-three-systems)).

**Verified**

* From nothing with one command; then by hand from outside: a guest, a repeated registration with the same answer, a wrong type refused by storage, upload, confirmation, "not found" for another guest, an echo and back in 0.4 s.
* Postgres, storage and Jobline stopped one after another: `/readyz` said 503 within 0.8 s each time and named it, `/healthz` answered in 3 ms all along, and 200 came back by itself.
* Border violations planted: a module using another's store, and a new folder nobody declared. Both fail the check. A field removed from an answer fails the compatibility check.

* **On R2**, once, by changing only the five storage settings: `/readyz` 200; confirming before the upload refused; an upload of another type or one byte more refused by R2 with 403; the right one taken and confirmed; the test object deleted.

**Review 1** (2 blockers, 12 should fix, 7 minor, all fixed). Both blockers were about a database that falls silent instead of failing: `/readyz` took 11.5 s for an operator, and the relay stopped for good, while calls were still accepted. The same fault had been fixed in the Go server and not looked for here. Also: hanging storage took the threads that everything else needs; calls on one connection could share a trace; answers on an open connection came 40 ms late; a missing setting showed a secret in its error; an event of a new kind was lost during an update; and seven guarantees had no test that could fail.

After the fixes, 15 faults were planted: 14 were caught at once, and the last after its test had been made stricter. The border rules were rewritten; seven planted violations are caught that the first version didn't see.

**Review 2** (no blocker, 4 should fix, 3 minor, all fixed): after database connections went dead, `/readyz` needed up to 150 s to find its way back when nobody else called; a password with an unescaped `%` still reached the log; and the test against the 40 ms delay couldn't fail.

## Part 9: across the systems

**Built:** `tests/`, with the real programs as processes: a file's whole way, one request as one trace, outages, clean stops, and a kill test that kills the backend, Jobline and the workers at random. `just dev-observed` with Grafana ([0087](../decisions.md#scope-and-way-of-working)).

**Verified**

* The kill test: every accepted echo exists once, is done once, and both databases tell the same story of it to the last event, with hundreds of repeated calls and 14 kills in each run.
* One echo in the local Grafana, asked through its own interface: 27 steps in one trace through all four programs, its log lines found by the trace ID, the metrics on the dashboard.

**Review 1** (together with the backend's second). The kill test took Jobline's word for what the workers did: with a worker library that ran every handler twice it still passed. Now the pretend workers write down what really ran, and the test holds that against the attempts and the kills. The same doubled library fails it.

**What the tests found:** the backend never switched its tracing on, and ended before its own loops were closed, because uvicorn raises the signal again. The first version of the kill test killed programs that had nothing to do, and proved little; now it waits until all are at work.

## The last review, of the last fixes

No blocker, 1 should fix, 3 minor, all fixed. The check that keeps the database password out of the log could itself show a part of it, for a password with a `/`. Go let a positive number have one digit more than Python. An idle ask that was cut off counted as a long outage. Two fixes had no test that could fail. Each of the four has one now, and four planted faults are caught. The same reviewer then confirmed the fixes, and found one more kind of password that got past the check, with an `@` and a `/`; the rule is simpler and stricter now, and was tried on 6,000 random passwords.

**A fresh clone**, with the local data deleted: `just setup`, `just dev`, a walk through the API, every dependency stopped in turn, and `just check` in 6 min 44 s, all passing.

## Things to know

* **The GitHub remote is the owner's.** The private repository `OadeO6/quranp` was created at 12:33:54 UTC and got the first four commits at 12:34:12, not by this session or its reviewers, so the owner was asked. **Confirmed by the owner, through the design session, after the report was written:** they created it and pushed those commits themselves. It stays as it is. This session still pushes nothing: the owner hasn't chosen yet between a push after each reviewed part and one at the end.
