# 2026-12-14: the owner's rules for processing

## What the owner said

**On idle containers.** We had written that the scheduler should "keep GPU containers busy". The owner: we are just starting out and can't afford containers that stay alive without need; that is why memory snapshots are used, with a start of about 7 s. The idle wait should be configurable, with the bare minimum as default. → [0007](../decisions/0007-nothing-kept-warm.md)

**On moving CPU jobs.** Only when the GPU queue is free and the CPU queue is overwhelmed. Modal is strictly for GPU mode, so a moved job becomes a GPU job. It must never affect normal GPU jobs, should happen only when the Modal containers are idle, and needs a limit, "maybe something like 20 min" of audio an hour. → [0005](../decisions/0005-modal-gpu-only.md), [0006](../decisions/0006-cpu-to-gpu-moves.md)

**On tracking.** A solid way to follow progress, even if not fine-grained; to see whether something is stuck; and to time how long a job spends in each place, including the queue. → [0010](../decisions/0010-every-job-trackable.md)

**On reuse.** Don't process audio again that was already processed, in either mode, unless we force it. → [0009](../decisions/0009-never-process-twice.md)

**On versions.** The engine stays at version 0 until we officially deploy, but a result must be traceable to the version that made it. → [0011](../decisions/0011-version-zero-traceable.md)

**On the engine.** It can now run several jobs at once ([0004](../decisions/0004-two-jobs-at-a-time.md)). Inefficient steps may be fixed. Be careful not to repeat its poor design. → [0012](../decisions/0012-rebuild-engine-cleanly.md)

**On the roadmap.** First a simple auto-caption mobile app as a small MVP, with little traffic. Right after it, a social platform for Quran videos, used from many countries, where every posted video is processed. → [product and scope](../context/product-and-scope.md)

## What we considered

* **How to keep moved jobs away from GPU jobs.** Modal fills running containers by itself, so sharing them would break the owner's rule. Separate containers cost a little more and keep it. → [0021](../decisions/0021-moved-jobs-run-apart.md)
* **Which jobs to move.** Oldest or shortest first? The limit is counted in minutes of audio, so every choice saves the CPU servers the same work. The front of the queue helps the most people.
* **What the two products mean for the design.** Results have to be reusable in any language without listening again. → [0022](../decisions/0022-analyse-then-caption.md)

## What came out of it

The first set of design documents. The owner's review of it is in [2026-12-21](2026-12-21-scope-and-docs.md).
