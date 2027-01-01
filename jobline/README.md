# Jobline

A job system for background work, with Postgres as its source of truth. A project declares its kinds of job and its pools in one file; Jobline keeps the jobs, hands them to workers, notices when one is lost or stuck, tries again, and tells the project what became of them.

It knows nothing about the project it works for.

## What it promises

* **No job is lost.** A job is in the database before anyone is told it exists, and leaves it only finished.
* **The same key is the same job** while it waits or runs, and if its kind reuses results also afterwards. Repeating a call never starts a second one.
* **One attempt at a time.** A job is given out again only when its attempt is over; a worker that comes back late is refused, and its result doesn't count.
* **Every change is told.** Events are saved with the change they report and repeated until received.

A worker can die after its work took effect and before it could say so; the job then runs again. So what a job does should be safe to repeat.

## Folders

| | |
|---|---|
| `api/` | the contracts, written by hand: `client.yaml`, `worker.yaml`, `config.schema.json`, and example messages |
| `server/` | the server, in Go |
| `python/` | the Python libraries: `jobline-client` asks for jobs, `jobline-worker` runs them, `jobline-testing` has a pretend worker and a real Jobline for tests |

After changing a contract, run `codegen.sh`. The generated code is committed.

## Run it

It needs Postgres 18 and a configuration file ([what it may say](api/config.schema.json)). Settings come from the environment; `jobline help` lists them. The number of database connections is part of the database's address: `…?pool_max_conns=20`.

```
jobline migrate                        # once for each new version, also while the one before is at work
jobline keys add client my-service     # prints a key
jobline keys add worker my-worker
jobline serve                          # as many copies as you like; one is active
```

| address | what |
|---|---|
| `/healthz` | alive, with version and build; asks nothing else |
| `/readyz` | 200 on the active copy with a working database, otherwise 503. A client's key also learns what each check found. Send traffic only where it says 200 |
| `/metrics` | Prometheus metrics |

**Asking for jobs.** `jobline_client.enqueue(connection, NewJob(...))` writes the job into the outbox table inside your own transaction; a `Relay` brings it to Jobline. `EventVerifier` checks the events that come back; store each event's `id` together with what it causes, because it can arrive more than once.

**Running jobs.** A worker is one function:

```python
async def handle(job, progress):
    progress.mark("drawing", 1, 4)
    return {"place": await draw(job.input["page"])}


await Worker(Protocol(url, key), handle, pools=["slow"], slots=2).run()
```

**Events.** Every change of a job goes to the project's address (`JOBLINE_EVENTS_URL`) as a CloudEvent, signed as [Standard Webhooks](https://www.standardwebhooks.com) describes, until it is answered 2xx.

## Work on it

`go test ./...` in `server/` needs Docker: the tests run against a real Postgres, and the ones in `server/test/` run the real program and kill it.
