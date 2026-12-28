# 2026-12-28: building milestone 2, the log

Kept by the building session as it goes, one section per part: what was built, how it was verified, what each review round found. The brief is [the handover](2026-12-28-milestone-2-handover.md); the goal is [milestone 2](../milestones.md#milestone-2-real-captions-end-to-end-on-cpu).

**How a part gets done:** built with its tests, verified for real, then reviewed by a subagent with a fresh context, again and again until nothing that matters is left.

## Agreed with the design session before the start

* **The parts**, in this order: CI and the light engine parts; the engine move; the engine's outside; contracts and Jobline; the files path; translations and result format 1; requests; the CPU agent; the command-line tool; across systems; closing. Translations come before requests, unlike in the brief, so that requests can be tested all the way to `done`.
* **Whose request fails** when a mode can't work: [0089](../decisions.md#the-job-system).
* **The key of an `extract` job:** [0090](../decisions.md#the-three-systems).
* **Releases and reruns:** [0091](../decisions.md#the-job-system).
* **The caption gate** runs on the pilot set, and on the engine's own long recordings of about 20 and 58 minutes, one at a time and at low priority. Every sample video is 90 s or shorter, so the pilot set alone would say nothing about long ones.
* **The moved core keeps its formatting**, outside ruff and strict mypy, in one clearly bounded place.
* **History:** after the engine's history is imported, `main` is merged into this branch instead of rebasing it, because a rebase would flatten that history.
* **This machine is shared.** Free memory is checked before each replay; when an engine process wouldn't fit, the replay waits. This work's local stack has a name and ports of its own.

## Open, for the GPU milestone

* **A job already moved to the GPU when the GPU stops working**, while requests that asked for CPU still hold it. It should go back to the CPU queue instead of failing them ([0089](../decisions.md#the-job-system)). Milestone 2 has no GPU worker, so it can't happen yet.

## Open, for the owner

* Where the full replay sets (the 101 videos, the census, the truth sets) may run. Asked by the design session on 2026-12-28. The pilot set goes on meanwhile.
