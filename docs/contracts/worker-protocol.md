# Worker protocol

*Draft.* How anything that runs jobs plugs into the [job system](../job-system.md). A CPU node, a Modal account and a background worker look the same from there. Workers are written on the job system's Python worker library, which speaks this protocol; a worker itself only writes `handle(job, progress) -> result`.

A **worker** is a program on our side that asks for work: a CPU agent, a GPU worker or a background worker ([processor](../processor.md)). Its **places** are how many jobs it can run at once.

## The calls

All are made by the worker, over HTTP with its own key; never by anything on Modal. **The exact contract is code:** `jobline/api/worker.yaml`, with example messages beside it.

| call | does |
|---|---|
| `hello` | "I am here": what it serves, places, engine build, longest audio it takes. The answer says how often to report |
| `ask` | "I have *n* free places, and these attempts". Held open until there are jobs, or a while with none (long polling). Later, a GPU worker also says whether its account probably still has a container running |
| `started` | "I am about to run attempt *x*". The work begins only after the answer; later with the Modal call's ID for a GPU job |
| `report` | progress marks and signs of life. It names every attempt the worker runs, and the answer says for each: go on, stop, or over |
| `finish` | done with the result (large ones stored first, and named here), failed with the reason and whether another try can help, or stopped as asked; later, a GPU worker adds what the call cost |
| `bye` | "I am going away": no more work for my places |

What a worker **serves** is processing in mode `cpu`, `gpu` or `moved` (CPU jobs moved to the GPU), or one or more background kinds such as `extract`. A background worker gives no engine build and sends no progress marks, only signs of life.

**Sessions.** A worker makes a random session name each time it starts and sends it with every call. A restarted worker is therefore never mistaken for the one before it, and a new version can start while the old one finishes its jobs.

**Every call is safe to repeat:**

* `started`, `report` and `finish` are matched by attempt, and marks by their number, so a repeat after a lost answer changes nothing.
* An `ask` whose answer was lost strands nothing: the worker names the attempts it has, and gets any other that was given to it again.

* A session has one open `ask`; a new one ends the one before.

**When a worker was cut off.** A session silent for too long loses its attempts, but not its place: its next call brings it back, and it can ask for work again. A session Jobline doesn't know, or that said `bye`, is refused; the worker drops what it has and says `hello` with a new one.

## What an attempt's end means

An attempt belongs to its worker until it finishes, or until Jobline declares it lost: no sign of life for too long, never started, or not stopped after being asked ([0077](../decisions.md#the-job-system)). From then on every call about it is answered "over", its `finish` is refused, and only the next attempt's result can count.

| the worker says | nobody asked it to stop | asked: stuck, or over its time limit | asked: nobody needs the job |
|---|---|---|---|
| done | done | done | cancelled |
| failed | tried again after a wait; failed after the last try, or at once when another try can't help | counts as a failed try | cancelled |
| stopped | back to its place in the queue; doesn't count as a try | counts as a failed try | cancelled |
| nothing (declared lost) | back to its place in the queue; the first ones don't count as tries | counts as a failed try | cancelled |

## What a job gives a processor worker

The job ID and attempt, the options, the place of the working audio, the place to write the result, and the time limit. Nothing about the request, the file or the person.

## What a Modal call is given and returns

| in | out |
|---|---|
| a link to the working audio that expires after an hour; the options; the attempt number | the processing result ([result](result.md)) |

Along the way it puts its progress marks into Modal's queue under the attempt number. Nothing else.
