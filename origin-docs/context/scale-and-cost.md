# Scale and cost

Worked out from [facts.md](facts.md). Everything here is an **estimate**: we have no real traffic yet.

## Cost of one job at low traffic

With little traffic, most GPU jobs start cold: about 7 s to start, 4 s of work for a short clip, then 17 s until the container is gone. That is about 28 s billed, or **about $0.01 a job** (F3, F6, F8, F21).

* Most of that is starting and stopping, not work. This is why the idle wait is kept near its minimum.
* The $30 monthly credit of one Starter account would cover roughly 2,900 such jobs, close to **100 a day** (F20).

## Cost at higher traffic

Assuming 1 minute of audio per upload, busy machines, and nothing added for peaks:

| uploads a day | hours of audio a day | CPU servers needed | GPU container hours a day | GPU cost a day |
|---|---|---|---|---|
| 100 (mostly cold) | 1.7 | under 1 | 0.8 | about $1 |
| 10,000 | 167 | 2 | 4.4–5 | about $6 |
| 100,000 | 1,667 | 19 | 44–51 | $57–66 |

Uploads bunch up at certain hours, so a real CPU fleet would need perhaps two or three times those servers. GPU containers follow the load by themselves.

**The GPU column assumes two jobs per container.** For now each container takes one ([decision 0058](../decisions/0058-one-job-per-gpu-container.md)): about 22× real time instead of 33–38× (F2), so under steady traffic about 1.5 times the container hours. For 100,000 uploads a day that is about 75 hours, roughly $100 a day instead of $57–66. At low traffic it makes almost no difference.

The speeds behind this table were measured on recordings of about 3.5 minutes. Very short clips will be less efficient.

## At launch, is the GPU cheaper than a server?

Renting one CPU server costs about $4 a day whether it is used or not (F25). A GPU job costs about $0.01. **Below roughly 400 recordings a day, sending everyone to the GPU costs less than renting one CPU server**, and up to about 100 a day one account's monthly credit covers it.

This doesn't apply to a server we already pay for, and it means depending on Modal, with our servers as the backup. It is information for whoever writes the business logic. The processing system works either way, since every request names its mode.

## Storage, when nothing is deleted

About 5 MB per minute of video, counting the video, its audio and our working audio (F30). With one minute per upload:

| uploads a day | added each month | added to the monthly bill, every month (F27) |
|---|---|---|
| 100 | 15 GB | about $0.30 |
| 10,000 | 1.5 TB | about $28 |
| 100,000 | 15 TB | about $280 |

This is no concern at first. Two things to remember for later: the bill keeps growing even when traffic doesn't, and videos straight from a phone are much larger than our samples.

## What this tells us

1. **A busy CPU server and a busy GPU container cost about the same per hour of audio** (about $0.03–0.05, depending on F25). The GPU is about ten times faster. The real difference is idle time: a server is paid for while idle, a container is not.
2. **So the split between CPU and GPU must be a setting.** The right mix for the MVP will not be the right mix later.
3. **One Modal account goes a long way.** Ten GPUs at 33–38× real time is over 300 hours of audio per hour. Even 100,000 uploads a day needs about two containers on average. Extra accounts are useful for credit and as a backup; they are not needed for speed for a long time.
4. **Recordings without recitation are worth detecting early.** They cost a full run today (F18), and a social platform will have many.
