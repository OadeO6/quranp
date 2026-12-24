# The repository

Everything lives in one repository ([decision 0053](../decisions/0053-one-repository.md)):

```
quranp/
├─ docs/            these files
├─ contracts/       what passes between the systems: schemas and example messages
├─ jobsystem/       the job system ("Jobline"), reusable: server (Go), Python client and worker libraries, Modal runner
├─ processor/       the processor: runs the engine
│   ├─ engine/      the engine package (Python)
│   ├─ cpu-agent/   the worker on each node
│   └─ gpu/         the GPU worker (built on the Modal runner) and our Modal function
├─ quranp/          quranp's services
│   ├─ requests/    Python, FastAPI: the door, with the files/ and translations/ modules inside
│   ├─ extract-worker/ the background worker for `extract` jobs, owned by the files module
│   └─ jobs.yaml    quranp's configuration of the job system: kinds, pools, rules
├─ cli/             the `quranp` command
├─ checks/          comparing engine versions: replay, scoring, blind reading
└─ deploy/          start everything here, or on the server
```

## Who may use what

**The three systems never use each other's code** ([0063](../decisions/0063-three-systems.md)). They share only `contracts/` and two libraries: the job system's client and worker libraries, and the engine package in its light sizes, which *files* and *translations* install. Inside *requests*, the *files* and *translations* modules use only each other's functions, never each other's tables. All of this is checked automatically.

**`jobsystem/` imports nothing from the rest of the repository.** It doesn't even know that quranp exists. Workers use its Python library. It has its own versions and change log, and can move to a repository of its own when a second project uses it ([0060](../decisions/0060-reusable-job-system.md)).

The engine is the one shared package, and is installed in three sizes:

| part of the engine | used by | needs |
|---|---|---|
| `engine.audio`: extract and identify audio | files | ffmpeg only |
| `engine.translate`: text from a source | translations | the translation data, no speech models |
| the whole engine | workers | models and their libraries |

*Files* uses the engine's own extraction because the audio must be identical to what the engine was tuned on.

## Not in the repository

* **Models and data** (several GB): one bundle with a list of its contents and a checksum, kept in object storage. The checksum is part of the engine's `build`.
* **Test recordings.** They stay where they are today, outside git.
* **Secrets** ([access-and-secrets](access-and-secrets.md)).

## On a developer's machine

One command starts the requests service, the job system, a database, a local stand-in for object storage and a **pretend worker** ([testing](testing.md)). No models, no GPU and no Modal account are needed to work on anything but the engine.
