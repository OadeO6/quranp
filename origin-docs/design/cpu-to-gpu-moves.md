# Moving CPU jobs to the GPU

When too many jobs wait for the CPU servers and the GPU side has nothing to do, a few jobs may move across. The owner set the rule ([decision 0006](../decisions/0006-cpu-to-gpu-moves.md)); this page says how it works.

## A job moves only if all of these are true

1. **The CPU queue is overwhelmed:** a job joining it now would wait longer than a set limit (5 min proposed). This looks ahead at the work in the queue, so it reacts before people have already waited that long.
2. **The GPU side is idle:** no GPU job is waiting **or running**.
3. **The limit is not used up:** at most 20 minutes of audio moved in the last 60 minutes.

A moved job becomes a GPU job. Nothing runs in CPU mode on Modal. The result records that it was moved.

The *jobs* service applies these rules. Moved jobs go to places of the kind `moved`. A GPU worker runs them as ordinary calls, but counts them against their own limit. An account can be allowed to take them or not.

## Which jobs move

The ones next in line. Moving a minute of audio saves the CPU servers the same work whichever job it comes from, but a job at the front holds up everyone behind it, so taking that one helps the most people.

A recording longer than 20 minutes can never move, because it doesn't fit the limit.

## How normal GPU jobs stay unaffected

A GPU job may arrive while a moved job is still running. Two things protect it:

* **They never share a container with a GPU job.** While GPU containers take one job each ([decision 0058](../decisions/0058-one-job-per-gpu-container.md)), this holds by itself. If containers go back to two jobs, moved jobs need containers of their own again ([decision 0021](../decisions/0021-moved-jobs-run-apart.md)), because a GPU job beside a moved one runs 17–39 % slower (F4).
* **They never take the last GPUs of an account.** Some are always left free for GPU jobs.

**What this costs:** a moved job usually pays its own start and idle wait. With the 20-minute limit fully used, that is about 80 s of container time an hour, or **about 3 cents an hour** (*estimate*). Protecting GPU jobs is worth that.

## Open to challenge

* **Condition 2 is strict on purpose**, because it is the owner's rule as stated, confirmed again on 2026-12-23 (Q3). With steady GPU traffic something is always running, and then nothing would ever move. Since a moved job never shares a container with a GPU job, "no GPU job is *waiting*" would be enough at that point (Q3 in [open questions](../open-questions.md)).
* **If the limit is used up day after day**, the real problem is too few CPU servers.

Decisions: [0006](../decisions/0006-cpu-to-gpu-moves.md), [0021](../decisions/0021-moved-jobs-run-apart.md).
