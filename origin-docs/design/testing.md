# Testing

Two different questions, tested in different ways: **are the captions right?** and **does the system hold together?**

## Are the captions right?

The engine's existing method moves with it: old and new versions run over the same recordings, and every difference is read ([engine-move](engine-move.md), [releases](releases.md)).

## Does the system hold together?

**A pretend worker** speaks the real worker protocol, but returns a prepared result after a few seconds. It can also be told to be slow, fall silent, crash, report twice, or send nonsense. Nearly everything can be tested with it, quickly and without cost.

| test | what it proves |
|---|---|
| **contracts** | both sides of every call understand the same example messages, in Go and in Python |
| **the whole path** | a file goes in, the right result comes out, for video and for audio |
| **the rules of the queue** | turns, the 20-minute limit, failing clearly when a mode can't work, reruns. With a simulated clock, an hour passes in a moment |
| **killing things** | each service and the worker is stopped at every point of a request. The request must still finish, and exactly once |
| **the same request twice** | also at the same instant: one job, two answers |
| **many at once** | thousands of waiting jobs: the queue stays fast and fair |

**Killing things is the most important one.** [Orchestration](orchestration.md) promises that no crash loses a job. That promise is only worth something if we break it on purpose regularly.

## And for real

A pretend worker proves the plumbing and nothing more. So after every deployment, one short recording is processed **on a CPU server and on every Modal account**, and the result is compared with the known one. It costs about a cent per account. The engine's history shows why: every time this was skipped, the owner found the fault by hand.
