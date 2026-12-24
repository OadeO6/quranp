# Progress, time spent, and stuck jobs

All three come from one thing: **a list of events for every job**, in order, each with a time. Event names and fields are in [specs/jobs-and-events.md](../specs/jobs-and-events.md).

## Time spent in each place

When a job ends, its events are turned into one record: identifying the audio, **waiting in the queue**, starting (a cold GPU container shows up here), each part of processing, the translation, and the total. It also holds the mode, the worker, the length of the audio and the engine version.

**Never subtract the clock of one machine from the clock of another**; they differ. Waiting and starting are timed by the *jobs* service. Each part of processing is timed by the machine that runs it, which sends the duration.

These records answer questions such as "where do slow jobs lose their time?" and "do we need another server?". They also teach the system how long a job of a given length should take, which gives us:
* the waiting time shown to users;
* the point where the CPU queue counts as overwhelmed.

## Progress

Rough, but never invented. Processing is one piece of work: its parts are reported so that people can follow it, not so that it can be continued from one ([decision 0046](../decisions/0046-two-pieces-of-work.md)).

* Each part has a share of the total, learned from past jobs. The shares differ between CPU and GPU.
* The longest parts can count their own progress: listening (windows done out of the total) and the two longest repair passes (stretches of sound done). Together they are about three quarters of a run or more (F32).
* Between two marks, the shown progress moves on with the expected time, but never past the next mark, and never backwards. How the engine does this is in [engine-running](engine-running.md).
* What a caller sees: `waiting, about 2 min` → `processing, 40 %, about 50 s left` → `done`.

## Lost and stuck are different problems

| | what it looks like | what happens |
|---|---|---|
| **lost** | the machine stopped sending its regular sign of life | the job goes back to the front of its queue for another machine; the silent machine gets no new work until it reports again |
| **stuck** | signs of life arrive, but the engine has made no progress mark for 2 minutes | we record where in the code it is hanging, stop that engine process, and try once more elsewhere. Stuck twice: the job fails and we are alerted |
| **finished, not reported** | the result is in storage but the "done" message never came | the *jobs* service finds the result and closes the job |
| **queue not moving** | the oldest waiting job is too old, or no machine is alive | alert |

The *jobs* service checks all four every few seconds. The limits are in [specs/settings.md](../specs/settings.md).

**A weak point:** until enough jobs have run, the expected time per part is a guess taken from the engine's own measurements. That affects the waiting times we show, not the detection of stuck jobs.

Watching the whole system instead of one job is covered in [monitoring](monitoring.md).

Decisions: [0010](../decisions/0010-every-job-trackable.md), [0025](../decisions/0025-events-timed-locally.md), [0051](../decisions/0051-progress-marks.md).
