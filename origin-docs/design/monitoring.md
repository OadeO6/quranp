# Monitoring

Progress ([progress-and-timing](progress-and-timing.md)) is about one job. Monitoring is about all of them: is the system healthy, where does time go, and what needs a person?

## Four views

**1. Right now**
* CPU and GPU queues: how many wait, how old the oldest is, the expected wait for a new job
* the queues of background jobs, such as extraction: how many wait, how old the oldest is, how many failed their last try
* running jobs: which machine, which step, how far, how long
* CPU nodes: alive or silent, places used, free memory, engine version
* GPU accounts: running containers, places used, healthy or paused

**2. One job, from start to finish**
Every event with its time, every attempt with its machine, where the time went, and the error if there was one. This is what we open when someone asks "what happened to my video?".

**3. Over time**
* waiting, starting and running times: the usual case and the slowest 5 %
* how much audio each machine gets through
* cold starts, and how long they take
* failures by reason; retries; jobs moved from CPU to GPU
* how many requests were answered from an earlier result

**4. Quality of the results**
The share of results marked "a person should check this", with captions the engine is unsure of, or with no recitation found, **for each engine version**. A bad engine release causes no errors. It would show up here first.

## Alerts

How and where they are sent is decided when we build this. Each channel will be a small part that can be added or removed. What is worth an alert is clear already, and it should be few enough things that each is taken seriously:

| alert | means |
|---|---|
| oldest waiting job over the limit | too little capacity, or nothing is being handed out |
| no CPU node alive, or no GPU account usable | half the system is down |
| a node went silent, or an account was paused | capacity lost |
| a job got stuck twice, or failed with an internal error | an engine problem worth looking at |
| failures well above normal | something has just broken |
| one of our services isn't running | nothing else on this list can be trusted |

The last one can't be checked from inside. A simple outside service calls a health address every minute and raises the alarm when the answer is missing or late.

## Where the numbers come from

**From the job records and events we already keep.** Charts are drawn by a ready-made tool (Grafana) that reads them through a view each service offers for this ([decision 0044](../decisions/0044-monitor-from-job-records.md)). There is no second system that could tell a different story.

Machines add a little about themselves with each sign of life: free memory, places used, and the CPU time taken away by the cloud host. That last one has already distorted measurements on our current server.

**Logs** are for details. Every line carries the request's trace ID (W3C Trace Context), so all lines about it can be found together, whichever service or machine wrote them. When an engine process crashes or hangs, its last state is stored with the attempt.
