# The engine as a package

The engine is an installable Python package. It knows nothing about queues, servers, Modal, storage or callers.

## Two calls

| call | in → out | used by |
|---|---|---|
| **process** | audio → recited words, caption breaks, times, flags | workers |
| **translate** | a processing result + a source → the text of each caption | the *translations* module of *requests* |

They match the two real pieces of work ([decision 0046](../decisions/0046-two-pieces-of-work.md)), and **today's code already works this way**: everything that needs the audio happens in one run (F15), and another translation is made from the finished result alone (F14). Moving the engine doesn't have to invent this split.

* `translate` works without the speech models and their large libraries (F26). The *translations* module can therefore install a light version of the package.
* **Waqf** changes where captions break, so it belongs to *process*. A result with waqf and one without are two results. It is off by default. If it is used often, both could be made in one run, because choosing the breaks takes only about 0.4 s for a minute of audio.

## What it looks like from outside

A sketch to discuss, not a fixed interface:

```python
engine = Engine.load(models, config)                  # once per process
result = engine.process(audio, options, on_progress, cancel)
text   = translate(result, source="yusuf_ali")        # no models needed
```

* Everything it needs is passed in. Everything it makes is returned.
* It reports how far it is, and can be asked to stop. How, and how models are shared, is in [engine-running](engine-running.md).
* What it returns is described in [processing-result](../specs/processing-result.md).
* Failures come back as clear kinds: unusable audio, too long, out of memory, cancelled, internal error.

## What we leave behind from the experiment

| today | the trouble it causes | instead |
|---|---|---|
| 133 environment variables, some changed for each job | hidden effects; one job per process | a handful of settings at load, options passed with each call ([the list](../specs/engine-settings.md)) |
| per-job state in module globals | one job per process; state can leak into the next job | state belongs to the call |
| the engine picks the machine, uses ssh, calls Modal | can't be changed or tested alone | the jobs service and the workers do that |
| caches written inside the engine's own folder | jobs share files on disk | a scratch folder per job |
| results and errors written as files, exit codes read by the caller | the caller has to guess what happened | returned values and clear errors |
| says nothing until it is finished | no progress, and a hung job looks like a slow one | progress is reported while running |
| research and product files in one folder, loaded by path tricks | nobody can tell what ships; a copy once loaded the wrong code | a normal package with only what runs |
| preview video inside the pipeline | not our job | removed |

Decisions: [0052](../decisions/0052-few-engine-settings.md), [0012](../decisions/0012-rebuild-engine-cleanly.md), [0016](../decisions/0016-knowledge-points-one-way.md), [0046](../decisions/0046-two-pieces-of-work.md).
