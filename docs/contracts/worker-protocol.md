# Worker protocol

*Draft.* How anything that runs jobs plugs into the [job system](../job-system.md). A CPU node, a Modal account and a background worker look the same from there. Workers are written on the job system's Python worker library, which speaks this protocol; a worker itself only writes `handle(job, progress) -> result`.

A **worker** is a program on our side that asks for work: a CPU agent, a GPU worker or a background worker ([processor](../processor.md)). Its **places** are how many jobs it can run at once.

## The calls

All are made by the worker, over HTTP with its own key; never by anything on Modal.

| call | does |
|---|---|
| `hello` | "I am here": what it serves, engine build, places, longest audio it takes |
| `ask` | "I have *n* free places". Held open until there are jobs, or a while with none (long polling). A GPU worker also says whether its account probably still has a container running |
| `started` | "attempt *x* is running", with the Modal call's ID for a GPU job |
| `report` | progress marks and signs of life. The answer can be "stop" |
| `finish` | the result's place (stored first), or the failure and its reason; a GPU worker adds what the call cost |
| `bye` | "I am going away": no more work for my places |

What a worker **serves** is processing in mode `cpu`, `gpu` or `moved` (CPU jobs moved to the GPU), or one or more background kinds such as `extract`. A background worker gives no engine build and sends no progress marks, only signs of life.

Every call is safe to repeat: `finish` and `report` are matched by attempt, so a repeat after a lost answer changes nothing.

## What a job gives a processor worker

The job ID and attempt, the options, the place of the working audio, the place to write the result, and the time limit. Nothing about the request, the file or the person.

## What a Modal call is given and returns

| in | out |
|---|---|
| a link to the working audio that expires after an hour; the options; the attempt number | the processing result ([result](result.md)) |

Along the way it puts its progress marks into Modal's queue under the attempt number. Nothing else.
