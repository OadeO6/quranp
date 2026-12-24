# 2026-12-12: from experiment to product

## What the owner raised

The engine's folder started as a pure experiment, and its files and interface were shaped by that. Now that the engine works, is this structure right for building the product, or does it need to be packaged differently?

## What we looked at

* The engine is Python. About 62 modules run in production, beside some 170 research files (F19).
* It chooses its own machine, and can handle only one server and one active Modal account.
* One process can run only one job, because settings and state are shared across the whole process (F12).

## What came out of it

* The structure is not fit for a product as it is: package the engine, and move the choice of machine out of it ([0012](../decisions/0012-rebuild-engine-cleanly.md), [0016](../decisions/0016-knowledge-points-one-way.md)).
* A new repository, with engine work moving there ([0003](../decisions/0003-new-repository.md)).
* Several CPU servers and several Modal accounts, as "nodes" ([0002](../decisions/0002-own-cpu-servers-modal-gpu.md)). The owner's reasons for several accounts: spreading cost and credit, a backup, and more GPUs at once.
* Queues by CPU and GPU, not by user plan. The owner's reason: "we might decide to make a particular free user's work run on GPU" ([0001](../decisions/0001-queues-by-mode.md)).

## How we work

The first proposals were too close to a list of standard parts, and asked the owner to choose between technical details. The owner asked for real system design: technical choices made and explained by engineering, business choices brought to the owner. This is a design discussion, not the start of building.
