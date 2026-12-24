# 0053. One repository for all services, with strict borders

| status | decided by | date | how sure |
|---|---|---|---|
| current | engineering | 2026-12-21 | likely |

**Situation.** Modular services (0047) could each have a repository of their own.

**Decision.** One repository. Services share only the contracts, never code, and that is checked automatically.

## Why

* A change to a contract and to both of its sides is one change.
* One place to look, and one command to start everything.
* Splitting later is easy, because the borders are already there.

## Other options

* **A repository per service:** suits many teams. For one small team it means doing every change several times.

## What it costs us

The borders need a check, because nothing else stops someone from crossing them.

## Would change our mind

Separate teams working on separate services.

## See also

* [design/repository.md](../design/repository.md)
* [0047. Modular services, each in the language that suits it](0047-modular-services.md)
