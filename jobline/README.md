# Jobline

A job system for background work, with Postgres as its source of truth. A project declares its kinds of job and its pools in one file; Jobline keeps the jobs, hands them to workers, notices when one is lost or stuck, tries again, and tells the project what became of them.

It knows nothing about the project it works for.

## What it promises

* **No job is lost.** A job is in the database before anyone is told it exists, and leaves it only finished.
* **The same key is the same job.** Asking twice never starts a second one.
* **One attempt at a time.** A job is given out again only when its attempt is over; a worker that comes back late is refused, and its result doesn't count.
* **Every change is told.** Events are saved with the change they report and repeated until received.

A worker can die after its work took effect and before it could say so; the job then runs again. So what a job does should be safe to repeat.

## Folders

| | |
|---|---|
| `api/` | the contracts, written by hand: `client.yaml`, `worker.yaml`, `config.schema.json`, and example messages |
| `server/` | the server, in Go |
| `python/` | the Python libraries: `jobline-client` asks for jobs, `jobline-worker` runs them |

After changing a contract, run `codegen.sh`. The generated code is committed.
