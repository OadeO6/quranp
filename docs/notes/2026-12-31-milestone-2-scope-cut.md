# 2026-12-31: milestone 2, cut to what it needs, in two tracks

The owner, 2026-12-31: "the correctness of the engine tests should be done on Modal GPU, so basically stuff that can be done faster with GPU should be done on Modal. And let's drop anything that can really be dropped. This is taking too long."

Milestone 2 has taken four days, most of them on Jobline's verification on a machine with about 60 % of its CPU withheld. This note is the design session's answer. It changes [milestone 2](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu) as written below. The building sessions carry it into `milestones.md` and a decision line on their branch.

## Two tracks at once

| track | worktree, branch | what | where it runs |
|---|---|---|---|
| **A: the system** | `~/quranp-m2`, `milestone-2` | Jobline (finishing), then the files and extract worker, translations, requests, the command-line tool, the tests across the parts | this machine |
| **B: the engine** | `~/quranp-m2-engine`, `milestone-2-engine` | the caption gate on Modal, `process` with its progress marks and stop, the CPU agent | Modal's GPU for the engine's correctness; this machine only for the code and the light tests |

Track B is merged into `milestone-2` when both are done. They touch different folders (`engine/`, `processor/`, `checks/` against `jobline/`, `backend/`, `cli/`, `tests/`).

## The engine's correctness, on Modal's GPU

Within [0101](../decisions.md#the-engine): profile `second`, 10 dollars at most in all, nothing kept warm, the gate's own app.

1. The pilot of 35 videos, the moved core beside the old engine in the same container, every difference read. Then its real cost and the projected cost of the full set go to the design session.
2. **The full set runs on the moved core, after the design session's go, without waiting for `process`.** `process` wraps the core and changes no computing. Proving the move doesn't need it, and waiting for it was the slowest path.
3. When `process` is built: the 35-video pilot again through `process`, on Modal.
4. On this machine, only the CPU path of the whole system: **3 recordings** (a raw video, a separate audio file, and one more) through `quranp process` on CPU, each compared with today's engine on CPU here. This was 10 to 15.

## Dropped from milestone 2

Each goes to [not-now](../not-now.md) with the milestone it belongs to.

* **A GPU request moving a waiting CPU job** ("Done when" 3). There is no GPU side yet; it comes with the GPU side.
* **The kill tests extended to the CPU agent and the extract worker** ("Done when" 6). Jobline and its worker library are kill-tested already, and both new workers use that library. The whole system's kill test comes with hardening.
* **One trace across every part as a condition** ("Done when" 8). What M1 set up stays; it no longer holds the milestone up.
* **A multipart upload resuming after a failed part as a condition** ("Done when" 7). Multipart uploads stay in, with their ordinary tests.
* **Planted faults outside Jobline.** Each part keeps its tests and one review by a fresh subagent against the written guarantees.
* **From 2026-12-31 on:** nothing has to work beside an older running version before the first production deploy, and no wall-clock runs at 30,000 or more waiting jobs (Jobline's scope cut, in the milestone 2 log on its branch).

## What still makes milestone 2 done

1. The pilot and the full set show the moved engine gives the same captions as the old one on Modal's GPU (every difference read). The pilot through `process` agrees too.
2. 3 recordings through the whole system on CPU here give captions identical to today's engine on CPU here, with the translation. Each result validates against format 1.
3. The same audio from two guests is processed once, and a second request joins the running job. Adding a source after the result needs no new processing.
4. `not_audio`, `too_long` and `gpu_unavailable` happen as written, and each can be rerun. Content swapped after its confirmation is refused.
5. Progress moves at least every ~15 s on CPU, and a cancel stops the work within one mark.
6. Every part was reviewed once by a fresh subagent against its written guarantees, real findings fixed. The docs and the code agree.
