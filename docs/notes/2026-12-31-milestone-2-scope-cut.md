# 2026-12-31: milestone 2, full scope, a lean way of checking it, in two tracks

The owner, 2026-12-31: "the correctness of the engine tests should be done on Modal GPU, so basically stuff that can be done faster with GPU should be done on Modal. And let's drop anything that can really be dropped. This is taking too long."

And, a little later, correcting the design session's first reading: "I am not saying you should drop the scope of the milestone. I believe implementation is not what is taking time, but the tests and processes you are running and waiting for … some of the runs are not really necessary and waste time. It makes no sense that it takes days just to implement features."

**The scope of [milestone 2](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu) stays as written: every feature and every "Done when".** The first version of this note dropped five items from it; that is withdrawn. What changes is **how the work is checked**: the runs that took the days.

## Where the days went

Implementation took the smallest share. The rest went to:
* **Full suites run again and again** on this machine. About 60 % of its CPU is withheld and the load is 70 to 150, so one Go build takes up to 20 minutes and one suite 20 to 40.
* **Review rounds that re-ran everything themselves**, for hours each, and measurement campaigns by wall clock at 30,000 to 300,000 waiting jobs.
* **Usage-limit pauses**, a large part of the wall time, and each fresh session reading in for about 300k tokens.

## Two tracks at once

| track | worktree, branch | what | where it runs |
|---|---|---|---|
| **A: the system** | `~/quranp-m2`, `milestone-2` | Jobline (finishing), then the files and extract worker, translations, requests, the command-line tool, the tests across the parts | this machine |
| **B: the engine** | `~/quranp-m2-engine`, `milestone-2-engine` | the caption gate, `process` with its progress marks and stop, the CPU agent | **Modal's GPU for every run of the engine on recordings**; this machine only for the code and the light tests |

Track B is merged into `milestone-2` when both are done. They touch different folders (`engine/`, `processor/`, `checks/` against `jobline/`, `backend/`, `cli/`, `tests/`).

## The engine's correctness, on Modal's GPU

Within [0101](../decisions.md#the-engine): profile `second`, 10 dollars at most in all, nothing kept warm, the gate's own app.

1. **The pilot:** 35 videos, the moved core beside the old engine in the same container, every difference read. Its real cost and the projected cost of the full set then go to the design session.
2. **The full set**, after the design session's go, runs on the moved core without waiting for `process`. `process` wraps the core and changes no computing.
3. **Through `process`:** when it is built, the 35-video pilot runs again through it, on Modal.
4. **On this machine,** only what the CPU alone does: 3 recordings (a raw video, a separate audio file and one more) through `quranp process` on CPU, each compared with today's engine on CPU here. This was 10 to 15; the engine's correctness is already shown on Modal.

## How checking works from now on (both tracks)

* **Whole suites run on GitHub's CI, not on this machine.** The owner, 2026-12-31: "the repo is public so you can make use of the github CI for most stuff instead of trying to run them slowly on this server". Asked whether the engine's code may become public that way: "lets keep it public for now", to be decided later whether it stays open source. The rules:
  * The building sessions may push only the branches `milestone-2` and `milestone-2-engine`, and throwaway branches `ci/<track>-<what>` for trees that aren't committed yet. A throwaway branch is assembled in a separate worktree with explicit paths. Never push or force-push `main`: the owner pushes `main`. Never delete a branch you didn't make.
  * Before every push, look at what goes out: no `.env`, keys, tokens or data, and no file the branch shouldn't have.
  * The workflows also run on a push to `milestone-*` and `ci/**`, and by hand (`workflow_dispatch`). That change is committed on the branch.
  * Read the results with `gh run watch` and `gh run view --log-failed`.
  * This machine runs only what CI can't: anything with Modal, quick tests of what was just changed, and the 3-recording CPU check.
* **While building:** run only the tests of what changed.
* **Before a commit:** run each affected suite once, as a whole. Run it again only to diagnose a failure.
* **The owner's rule stays:** each part is reviewed by a fresh, isolated subagent, which tries to break its guarantees. The reviewer reads the change and runs that part's tests once. It doesn't re-run every suite for hours or start measurement campaigns. A real finding is fixed and the fix checked by its own test. A second round follows only if the fix was large.
* **Real** means it breaks a written guarantee, or a test fails. Ideas that improve without fixing a fault go to [not-now](../not-now.md).
* **No more wall-clock measurement campaigns.** Tests that count pages and statements prove that cost doesn't grow.
* **Planted faults only for Jobline**, where losing or doubling work would hurt most. They are done there.
* **No side-by-side checks** of an older running version of Jobline before the first production deploy. Nothing is deployed; a development upgrade may stop the old program or reset the database. This is a pre-deploy item in not-now.
* **Kill tests of the new workers** (the CPU agent, the extract worker; "Done when" 6) stay. Each is short and runs once before its commit, because the worker library is kill-tested already.
* **Hand over at about 550k tokens.** Read lean: tail and grep run outputs, and let the reviewers read the code.
