# 0018. CPU servers ask for work; GPU jobs are sent

| status | decided by | date | how sure |
|---|---|---|---|
| replaced by [0049](0049-workers-plug-in.md) | engineering | 2026-12-14 | likely |

> **Replaced on 2026-12-21.** CPU servers and Modal accounts now plug in the same way. Two ideas remain: nobody logs in to our servers, and a lost connection to Modal doesn't lose a job.

**Situation.** Our servers are always on. Modal containers don't exist until there is work, so they can't ask for any.

**Decision.** An agent on each server asks for a job when it has room. For Modal, the scheduler starts the call and stores its ID. In both cases the scheduler decides which job runs.

## Why

* A server needs no open port, and we hold no logins to it.
* A dead server simply stops asking.
* With the stored ID, a restart on our side doesn't lose running GPU jobs (F22).

## Other options

* **Log in to servers over ssh, as today:** the control part would hold keys to every server and have to guess how busy each one is.
* **Send work to the servers over HTTP:** needs open ports and up-to-date knowledge of free places.

## What it costs us

Two ways of handing out work.

## Would change our mind

Servers that are themselves started on demand.

## See also

* [0049](0049-workers-plug-in.md)
