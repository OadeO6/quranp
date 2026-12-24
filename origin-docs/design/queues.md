# Queues

## Two queues: CPU and GPU

Each job arrives with its mode already chosen by the caller ([decision 0040](../decisions/0040-caller-chooses-the-mode.md)). The queues know nothing about free or paid users, so a particular free user's job can go to the GPU without any change here ([decision 0001](../decisions/0001-queues-by-mode.md)).

## Order within a queue

There are no lanes: every processing job in a queue is equal ([decision 0065](../decisions/0065-no-lanes.md)).

Turns are taken between users, oldest job first for each user. If one person sends 50 recordings, someone who sends one afterwards gets the next turn instead of position 51.

The queue doesn't need to know who the user is. The caller sends a neutral key with each job, and jobs with the same key share turns.

**What this costs:** the person with 50 recordings waits longer for the last one than with plain first-come-first-served.

**A batch of our own**, such as redoing old results ahead of time after an engine fix, gets its own turn key. It takes one turn at a time like any user, so a person waits at most one batch job longer.

## Who runs next

Workers ask for jobs when they have room, and the *jobs* service picks which one they get ([worker protocol](../specs/worker-protocol.md)).

* **CPU:** the workers are our [servers](cpu-nodes.md).
* **GPU:** the workers are [Modal accounts](gpu-accounts.md). Modal starts containers as needed, so this queue is normally empty and only builds up when every account is at its limit.

## If no worker of the mode can work

Requests of that mode **fail with a clear error**: `gpu_unavailable` or `cpu_unavailable`. A GPU request never runs on CPU by itself, nor a CPU request on GPU, except for the owner's limited moves ([decision 0062](../decisions/0062-no-gpu-means-a-clear-failure.md)). "Can't work" means that no GPU worker has been usable for longer than a short grace period (a setting, 2 min to start). When all GPUs are merely *busy*, jobs wait as usual. GPU jobs already waiting fail with the same reason; jobs already running carry on. The caller decides whether to try again later or send the request in CPU mode.

## When everything is busy

The queue grows; the system never refuses a job for being busy. A caller can ask for the expected wait beforehand, and decide for itself whether to send the job, choose the other mode, or tell its user to come back later.

Decisions: [0001](../decisions/0001-queues-by-mode.md), [0017](../decisions/0017-postgres-for-jobs-and-queues.md), [0020](../decisions/0020-take-turns-between-users.md), [0062](../decisions/0062-no-gpu-means-a-clear-failure.md), [0065](../decisions/0065-no-lanes.md).
