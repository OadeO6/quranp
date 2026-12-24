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

## Things to know

* **A remote exists that this session didn't create.** At 12:33:54 UTC the private GitHub repository `OadeO6/quranp` was created, and at 12:34:12 the first four commits were pushed to it from this machine. No command of this session or its reviewers did that. The brief leaves remotes and pushes to the owner, so nothing was changed or pushed since; the owner is asked whether it was meant.
