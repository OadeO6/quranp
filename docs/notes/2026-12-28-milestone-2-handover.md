# 2026-12-28: handover of milestone 2 to a new building session

The owner asked the design session to hand [milestone 2](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu) to a new Claude session in a fresh pane. Milestone 1 was built by another session and reviewed by the design session on 2026-12-27; it meets the bar, and its [report](2026-12-24-milestone-1-report.md) and [log](2026-12-24-milestone-1-log.md) show how it was done. **The same standard applies here**, and the design session reviews the work before milestone 2 is called done.

## 1. What you are building

Milestone 2 exactly as written in [milestones](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu): the engine as a package (its light parts first, then the move under the caption gate, then `process` with marks and stop), the backend's product path (extract worker, requests module, translations module, result format 1, multipart uploads, "a mode that can't work"), the CPU agent, the command-line tool, and CI that survives a network hiccup. Its "Done when" list is what you will be judged on.

## 2. Read before writing code

1. **The milestone 1 brief, [handover](2026-12-24-milestone-1-handover.md), sections 3 to 6:** the quality bar, how a part gets done, the rules, the report. They all apply here unchanged; this page only adds what is new.
2. `~/quranp/README.md` and `AGENTS.md`; `docs/README.md` (how a justified change is made), `docs/milestones.md`, `docs/repository.md`, `docs/requests.md`, `docs/engine.md`, `docs/processor.md`, `docs/queues.md`, `docs/consistency.md`, `docs/contracts/`, `docs/decisions.md` (note 0086 and **0088**: a request names one source file).
3. What milestone 1 built: read the code of `jobline/` and `backend/` before extending them; follow the patterns it set (the four parts of a module, the unit of work, the adapters, the wiring file, how tests prove guarantees).
4. **Before any engine work**, in the engine's old repository `~/quran_exp/engine1-fork` (read only): `AGENTS.md`, `docs/WORKING_AGREEMENTS.md`, `docs/VERIFY.md`, `docs/VALIDATION_INFRA.md`, `docs/CONCURRENCY.md`, and the last rounds of `docs/ISSUES.md`. They say how the engine's accuracy is protected; that protection moves with the code.

## 3. How to work this time

* **Another session is still in `~/quranp`.** The milestone 1 session (another pane in this tab) is finishing a small change with uncommitted files (`backend/requests/src/quranp_backend/app.py`, `main.py`, `platform/settings.py`, `backend/requests/tests/test_errors.py`, `dev/compose.yml`, `README.md`, `.env.example`). **Don't touch, stage or commit them.** Work in a git worktree of your own on a branch, for example `git worktree add ~/quranp-m2 -b milestone-2`, rebase it on `main` regularly, and merge into `main` when a part is reviewed and `main` is quiet, or at the end. Never push: the owner pushes.
* **Parts**, each built with its tests, verified for real, reviewed by an isolated subagent with a fresh context until nothing that matters is left, then logged. A suggested split (change it if you find a better one, and say why):
  1. the engine's light parts, `audio` and `translate`, and the bundle manifest;
  2. the engine move under the caption gate, on the pilot set;
  3. the engine's outside: `process` with marks and stop, error kinds, the result contract;
  4. the job contracts for `extract` and `process`, and "a mode that can't work" in Jobline;
  5. the files path: the extract worker with the content check of 0086, multipart uploads;
  6. the requests module;
  7. the translations module and result format 1;
  8. the CPU agent;
  9. the command-line tool;
  10. tests across the systems (kill tests with the CPU agent and the extract worker, one request as one trace), CI caching and retries;
  11. closing: a fresh clone, the docs and `AGENTS.md` in step, the report.
* **Backtrack** whenever it gives a better result, and re-review what you change.
* Log in `docs/notes/2026-12-28-milestone-2-log.md`; report in `docs/notes/2026-12-28-milestone-2-report.md`, shaped like milestone 1's.

## 4. Rules that are new for this milestone

* **The engine's old repository is read only.** Never edit, stage or commit anything in `~/quran_exp/engine1-fork`. To keep the history of the modules that move, run `git filter-repo` on a **copy** of it, never on the original. Don't read the sibling folders of `~/quran_exp` (`newc*`, `engine1`, `new_*`, and so on).
* **Accuracy is protected the engine's way.** The move changes no logic. "Identical" is checked by running the old and the new code over the same recordings **on the same machine**, and every difference is read, as `docs/VERIFY.md` in the old repository describes. Freeze a copy before a long run and never edit code under a running replay. A difference is not explained away: it is found and fixed.
* **Heavy runs on this machine.** It is a shared, burstable server: other projects' services run on it, and its CPU is throttled after long loads. Run replays at low priority (`nice -n 19`), with at most two engine processes at a time, and check CPU steal (`vmstat`, column `st`) before trusting a timing. **Run the pilot set only** (30 to 35 of the 101 real videos in `~/samples`, as `docs/VALIDATION_INFRA.md` describes). The full replay sets wait until the owner says where they may run: the `regular` server that used to run them doesn't answer.
* **Models and data** are large and untracked. Copy what the engine needs into a bundle folder outside any git repository (for example `~/quranp-bundle/`), described by the manifest that is committed. Never commit a model, a translation's data or a recording, and don't upload the bundle anywhere in this milestone.
* **Secrets:** the old repository's `.env` holds a Hugging Face token; never print, copy or commit it. `~/.env.r2` as before: not needed in this milestone. **No Modal**: nothing in this milestone runs on a GPU or spends credit.
* Everything else in the milestone 1 brief's rules holds: git and its explicit paths, no push, no remote, the process rules, decisions written down with their reasons, only the owner's questions go to the owner.

## 5. When you finish

Write the report, then stop and say that milestone 2 is ready for review. If you need a decision from the owner before then (for example where the full replay sets may run), ask it plainly in your pane and go on with what doesn't depend on it.
