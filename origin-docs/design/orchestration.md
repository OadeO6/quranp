# From request to result

There are only **two real pieces of work** ([decision 0046](../decisions/0046-two-pieces-of-work.md)):

| | **processing** | **translation** |
|---|---|---|
| what it does | listens to the audio; finds the recited words, their times, and where captions begin and end | writes the text of one source under those captions |
| needs the audio | yes | no |
| takes | seconds on a GPU, a minute or more on a CPU | well under a second once the source is loaded (F26) |
| done | once per audio | once per audio and source |
| waits in a queue | yes, CPU or GPU | no |

Processing is **one piece**. It either finishes or it doesn't; it can't be paused or continued halfway. The steps it reports (listening, repairing, …) exist only to show progress.

Everything else on this page is short bookkeeping around these two. Some of it, such as extracting the audio, runs as small background jobs ([jobs-service](jobs-service.md#kinds-of-job)).

## The way through

1. A caller sends a **request**: our ID of the file, CPU or GPU, and a source (or none, for the default).
2. *Requests* asks *files* **which audio this is**. The first time, *files* has the audio extracted and identified by an `extract` job: a background job with a queue of its own, so it never waits behind processing ([decision 0059](../decisions/0059-all-background-work-is-jobs.md)). That is quick (0.4 s for a one-minute video, F31), and it is done before processing is queued so that we never start a GPU only to find that we already have the result.
3. *Requests* asks *jobs* to **process that audio**. *Jobs* answers with one of three:
   * *already done*: here is the result;
   * *already running*: you will hear when it is ready;
   * *queued*.
4. A **worker** takes the job, processes the audio, reports progress and stores the result.
5. *Requests* asks *translations* for the **text from that source**.
6. The request is **done**, and the caller is told.

Asking later for another source repeats only step 5. With `force`, step 3 processes again, and the older result is kept for comparison.

## When something dies

**A worker dies while processing:** the whole job starts again from the beginning on another worker. The time already spent is lost, which is seconds on a GPU and minutes on a CPU. Trying to continue halfway would add a lot of complication to save very little.

**A service restarts:** each one writes down what it was asked before answering, and asking twice is safe. So it looks at its own records, asks again where it was waiting, and carries on. A restart doesn't disturb running jobs, because workers keep their result and report it when the service is back.

**A job may run twice** if a worker was only slow and not dead. The first result counts and the other is ignored. Processing changes nothing except its own result, so this is harmless.

**A lost Modal call:** the GPU worker saves each call's ID as soon as it starts it, and cancels any call whose job is no longer wanted. If the worker dies between starting a call and saving its ID, that one call runs with nobody following it; its job is given out again, and the cost is one job's worth of GPU time ([jobs-service](jobs-service.md#gpu-workers)). The container itself never contacts our services ([decision 0057](../decisions/0057-gpu-workers-on-our-side.md)).

More cases are in [failures](failures.md).

## Two requests for the same audio

One job, and both wait for it. Each keeps its own source.
* If one of them asks for GPU while the job still waits in the CPU queue, it moves to the GPU queue.
* If one is cancelled, the job goes on for the other.

## Cancelling

A waiting job is removed. A running one is asked to stop, and does so at its next progress mark ([engine-running](engine-running.md)). If it doesn't within 30 s, its engine process is ended and started again. Nothing of it is kept.

Exact states and events are in [specs/jobs-and-events.md](../specs/jobs-and-events.md).
