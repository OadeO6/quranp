# CPU nodes

A node is one of our own servers, plugged into the *jobs* service as a worker ([worker protocol](../specs/worker-protocol.md)). It runs a small **agent** and a few engine processes with their models loaded.

* **Places:** 2 jobs at a time on a 4 vCPU / 16 GB server, the best value measured (F1). It is a setting per server, so a bigger machine can have more.
* **Asking for work:** each engine process is a *place* and asks only when it is free ([jobs-service](jobs-service.md)). A slow or busy server therefore takes less by itself, and one that dies simply stops asking.
* **Connections go outwards only.** A server needs no open port, and we hold no login to it. Today's engine does the opposite, over ssh.
* **What a server tells us:** its engine version, CPU type, free places and free memory. It gets only jobs it can run: right version, enough memory (F11).
* **Adding a server:** install the engine package and models, give it a key, start the agent. It registers itself.
* **Removing one:** tell it to stop taking work, let it finish, switch it off.

## Things to watch

* **The current AWS server is a poor choice for real users.** It is a burstable type and has been measured slowing down 2–3× after long loads (engine `docs/TIMING.md` J).
* **A new CPU type must prove itself first.** The arithmetic has been pinned so that different CPUs agree, but a new type should reproduce known results before it takes real jobs.
* **Memory:** engine processes share the main model by themselves, so each further one costs about 1 GB plus what its job needs (F34, F11).
* **Growing and shrinking the fleet automatically** is not designed. For now servers are added by hand when the timing records say so.

Decisions: [0002](../decisions/0002-own-cpu-servers-modal-gpu.md), [0004](../decisions/0004-two-jobs-at-a-time.md), [0049](../decisions/0049-workers-plug-in.md).
