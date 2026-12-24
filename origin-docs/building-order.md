# Building order

In which order this could be built. **It is not a schedule and nothing has started.** Each stage ends with something that can be seen working.

| # | stage | at the end you can |
|---|---|---|
| 1 | **The engine as a package**: moved, new shell, `process` and `translate`, progress and stopping | run it from Python, watch its progress, stop it, and get the same captions as today |
| 2 | **The job system** ([job-system](design/job-system.md)): server, worker protocol, Python worker library, with the pretend worker. Built generally, configured for quranp | put jobs in both pools, watch them run, and kill things without losing a job |
| 3 | **The CPU agent** with the real engine | process real audio through the queue |
| 4 | **Requests, files, translations** and the command-line tool | type one command with a video and get captions: the whole path, on CPU |
| 5 | **The GPU worker** (the job system's Modal runner), and the Modal function it calls | do the same on GPU, with one account, then with two |
| 6 | **The finer rules**: moving CPU jobs, falling back, background work | overload the CPU queue and watch the rules work |
| 7 | **Monitoring and alerts** | see the whole system at a glance |
| 8 | **Engine improvements**: early exit, shared models | – |

* **1 and 2 don't depend on each other** and can go on side by side. Stage 1 is the riskiest and the least predictable, so it should start first.
* **From stage 4 on the system is usable** by a business backend that is being developed elsewhere.
* Recording events and times is part of stage 2, not 7. Monitoring only displays them.
* Every stage includes its own tests ([testing](design/testing.md)).
