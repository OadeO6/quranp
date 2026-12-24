# 2026-12-21: the engine from the inside, and the remaining parts

## What the owner said

* Go, Python, Rust and TypeScript are all fine. → *jobs* is written in Go ([0048](../decisions/0048-four-services.md))
* Go on with whatever is left of the design.
* Make sure every decision, conclusion, specification and consideration is written to files.

## What we measured, instead of assuming

All on our own server, at no cost, and without changing the engine:

* **Where the time goes** in four recordings (F32). Three places take 74–86 % of it.
* **The longest piece of work that can't be interrupted** (F33): about 15 s on a CPU.
* **Whether two engine processes share memory** (F34). They do, for the largest model. We had believed that everything was loaded twice.
* **What the engine's settings are** (F19): 133 of them, now all listed.

## What we considered

* **Three separate ways** to show progress, stop a job and notice a hang became one: marks. → [0051](../decisions/0051-progress-marks.md)
* **"Repair pass 12 of 30"** as progress was dropped. The number of passes isn't fixed (F36).
* **How to share models on the GPU.** Two ways are possible, and we can't tell yet which is better. So the design fixes the border and leaves the choice to a measurement. → [0050](../decisions/0050-one-interface-to-the-models.md)
* **One repository or several?** One. → [0053](../decisions/0053-one-repository.md)

## What we corrected

* An earlier page detected stuck jobs by comparing them with the expected time. That needs a history we don't have at first.
* Another said that each engine process on a CPU server has its own copy of all models. For the largest one that is wrong.

## What came out of it

New pages: [engine-running](../design/engine-running.md), [access-and-secrets](../design/access-and-secrets.md), [repository](../design/repository.md), [testing](../design/testing.md), [building-order](../building-order.md). New specs: [service-contracts](../specs/service-contracts.md), [processing-result](../specs/processing-result.md), [engine-settings](../specs/engine-settings.md).

With these, every part of the design has a first version.
