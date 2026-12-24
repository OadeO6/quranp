# Results and versions

## What is stored

| item | made once per | kept |
|---|---|---|
| working audio | audio | until someone asks for its removal ([files](files.md)) |
| **processing result**: words, caption breaks, times, flags | audio and processing options | long term |
| **translation**: the text for each caption | processing result and source | can always be made again; kept to save work |

A stored result never changes: a new version is a new item. It can therefore be handed out or copied any number of times without checking whether it is still current.

## What we hand back

Internally we store what the engine produces. Callers get a public format built from it, so the engine can change without breaking an app in use ([decision 0034](../decisions/0034-our-own-result-format.md)). It includes the marks for low confidence and "a person should check this". What to do with them is for the product to decide.

## Versions

The engine stays at **version 0** until the official launch ([decision 0011](../decisions/0011-version-zero-traceable.md)). "0" alone can't tell two results apart, so every result also carries:

* **build**: the exact code and the exact models and data it used. A changed model with the same code is a different build.
* **processing version** and **translation version**, separately. A fix in a translation then means making the texts again, which is cheap, instead of processing everything again.
* **where it ran**: mode, machine, and whether it was moved from CPU to GPU.

## Reaching old results after a fix

There is a **minimum accepted processing version**. Raising it means older results no longer count, so that audio is processed again when next asked for, or earlier as a batch of our own with its own turn key, which takes turns like any user ([0065](../decisions/0065-no-lanes.md)).

Raising it costs money in proportion to what is stored. It is meant for fixes of mistakes users should not keep seeing, not for every release.

Decisions: [0009](../decisions/0009-never-process-twice.md), [0011](../decisions/0011-version-zero-traceable.md), [0024](../decisions/0024-build-and-two-versions.md).
