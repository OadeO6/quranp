# 2026-12-29: resuming milestone 2 in a fresh session

The session that built milestone 2 so far stopped at a weekly usage limit on 2026-12-28 at 21:34 UTC, and its context had grown very large. Following the owner's rule (fresh sessions wherever possible), the design session retired it and hands the rest of [milestone 2](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu) to you. **Don't resume the old session.**

It was cut off before it could write its handover, so your first job is to rebuild the exact state yourself.

## Where the work is

* **Worktree `~/quranp-m2`, branch `milestone-2`.** Work there, not in `~/quranp` (another session uses that one).
* **Committed:** the decisions 0089 to 0092, CI hardening, the engine's core moved in with its history (not yet proven by the caption gate), and part 1 (the engine's light parts and the bundle manifest), last commit `2c31be9`.
* **Written, not committed:** 181 files (git's short list folds them into 129 entries), among them the decisions 0093 to 0101 and the owner's two rules in `AGENTS.md`: Jobline's part 4, parts 5 to 7 (uploads in parts, the extract worker, translations and result format 1, requests), and the command-line tool.

## Read first

1. In the worktree: `AGENTS.md` (note its two rules: **every part is verified by an isolated subagent** that runs the checks itself and tries to break the guarantees; **hand over at clean points** when your context grows large), then `docs/notes/2026-12-28-milestone-2-log.md`, the most complete record of the work, current to about 21:16 on 2026-12-28.
2. [The milestone 2 brief](2026-12-28-milestone-2-handover.md) and everything it lists. All of it still applies.
3. The decisions 0089 to 0101 in the worktree's `docs/decisions.md`; 0101 is the caption gate on Modal.
4. If you need the old session's last findings in its own words, its transcript is `~/.claude/projects/-home-ubuntu-quranp/f588d230-5621-4c4f-ac46-ecdf50d309e8.jsonl` (large: search near its end, don't read it whole). The runs it queued finished after it stopped; their output may still be under `/tmp/claude-1000/s/*/scratchpad/`. Read them for clues, but verify again rather than trust them.

## What was known when it stopped

* **Jobline's part was not clean.** Generated code identical; 8 of 9 Go packages passed, `internal/jobs` had 3 failures and stopped at about 10 minutes with some tests never run; the Python client and outbox: 96 passed, 2 failed; backend tests with migrations and the outbox: 28 passed, 2 failed, 1 error. Most failures were timeouts or 503 answers at a load of 95 to 139. **The cause is not settled:** before calling it the load, run the same tests on milestone 1's code under the same load.
* **A possible real fault:** with 100,000 jobs waiting in the outbox (a backlog a long outage could build), the query that picks the next ones to deliver ran for over 20 minutes. Confirm or rule it out, and fix it before Jobline's part is committed.
* **Parts 5 to 7 and the command-line tool:** the last review found nothing serious, but their verification was in progress and its reports were lost. A new kill test for requests was written.
* **Not started:** part 3 (`process` with marks and stop), the caption gate (decision 0101), part 8 (the CPU agent).

## Answered while you were away

**May the recordings and truth files in `~/quran_exp/generated_samples` and `~/quran_exp/reserch` be read for the full set?** Yes, read only: they are the engine's own validation data, described in its `docs/VALIDATION_INFRA.md`. The earlier attempts (`newc*`, `engine1`, `new_*` and the like) stay off limits.

## The caption gate (decision 0101), unchanged

Modal profile `second` only, checked before every run; at most 10 dollars in total; nothing kept warm; old and new in the same container on the same recordings; no token printed or baked in. First the 35-video pilot, then report its real cost and the projected cost of the full set to the design session and wait for its go; the full set runs once. Then 10 to 15 recordings on this server for the CPU-only paths, one at a time, at low priority. The harness is a throwaway check under `checks/`, verified like any part.

## The machine

Still overloaded by other projects. One heavy thing at a time, at low priority, every run with a hard time limit; no test may hang. Don't stop anyone else's processes.

## Your first reply

Before building anything: the state as you reconstructed it (each uncommitted file's part, what is verified and what isn't), the log brought up to date, and your plan for the rest of milestone 2. The design session checks it and tells you to go.
