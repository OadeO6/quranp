# Worker protocol

*Draft.* How anything that runs jobs plugs into the *jobs* service. A CPU server and a Modal account look the same from there ([decision 0049](../decisions/0049-workers-plug-in.md)), and so does a worker for background jobs ([decision 0059](../decisions/0059-all-background-work-is-jobs.md)). The reasoning is in [jobs-service](../design/jobs-service.md).

## Workers and places

A **worker** is a program on our side that asks for work: a **CPU agent** on each server, a **GPU worker** for each Modal account, or a **background worker** for background jobs such as extraction. Its **places** are how many jobs it can run at once: its engine processes, its account's GPUs, or its own processes.

## The calls

All of them are made by the worker, never by anything on Modal.

| call | does |
|---|---|
| `hello` | "I am here": what it serves, engine build, places, longest audio |
| `ask` | "I have *n* free places". The answer comes as soon as there are jobs, or after a while with none. A GPU worker also says whether its account has probably still got a container running |
| `started` | "attempt *x* is running", with the Modal call's ID for a GPU job |
| `report` | progress marks and signs of life. The answer can be "stop" |
| `finish` | the result, or the failure and why |
| `bye` | "I am going away": no more work for my places |

What a worker **serves** is either processing, in mode `cpu`, `gpu` or `moved` (CPU jobs moved to the GPU, [cpu-to-gpu-moves](../design/cpu-to-gpu-moves.md)), or one or more kinds of background job, such as `extract`. A background worker gives no engine build and sends no progress marks, only signs of life.

## The workers we need now

| | CPU agent | GPU worker | background worker |
|---|---|---|---|
| runs | on each CPU server | beside our services, one per Modal account | beside our services |
| serves | processing, CPU mode | processing, GPU mode and moved jobs | `extract`; later kinds as they come |
| its places | its engine processes | the account's GPUs, up to its limit | a few processes of its own |
| runs a job | in one of its engine processes | as one Modal call | in one of its processes |
| progress comes from | the engine process | Modal's queue, where the call drops its marks | none: its jobs take seconds |
| stops a job | asks the engine, then ends the process | cancels the call | ends the process |
| holds back when | the server is short of memory | the account is at its limit, out of credit, or failing | all its places are busy |

## What a Modal call is given and returns

| in | out |
|---|---|
| a link to the working audio, which expires; the options; the attempt number | the processing result ([processing-result](processing-result.md)) |

Along the way it puts its progress marks into Modal's queue, under the attempt number. Nothing else.
