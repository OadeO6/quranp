# Where it runs

```
 one small server, always on                     elsewhere
 ├─ requests        the door, with files         ├─ database server, managed for us
 │                  and translations inside      ├─ object storage
 ├─ job system      queues, watching, records    ├─ CPU nodes (the processor's CPU agents)
 ├─ one GPU worker per Modal account (processor)  └─ Modal accounts (our Modal function)
 └─ background workers  extraction, later e-mail …
```

* **Each service is a container of its own**, and all start with one command. At first they share a small server. Because they only talk over the network, any of them can move to its own server later without a change in code.
* **Not on a CPU server that runs jobs.** The engine uses a server's CPU completely, and everything else would become slow exactly when we are busy.
* **A managed database server**, with a separate database for each system: one for *requests* (a schema for each module) and one for the job system. It holds every job and result record, so good backups are worth paying for.
* **Object storage that doesn't charge for downloads**, since workers fetch from it all day. Cloudflare R2 fits: downloads are free (F27). Anything compatible with S3 can replace it.
* **A public address** for *requests* and for the workers' side of *jobs*. Everything else stays private. Each worker has its own key, which can be withdrawn without touching the others.
* **Memory:** *translations* used 0.9 GB with three sources loaded (F26). Offering all of them needs several GB, or loading them when needed.

## Looking after it

* **Backups:** the database provider makes them daily and can go back to any moment of the last days. Restoring one should be tried before launch, and not for the first time on a bad day.
* **If the database were lost anyway,** the results are still in object storage; the history of requests would be gone.
* **Updating a service:** the new one starts, the old one finishes its calls and stops. Contracts only gain fields, so services can be updated one at a time ([service-contracts](../specs/service-contracts.md)).
* **Changing a database** is part of the service's own update, and done so that the previous version still works with it.

Who may reach what is in [access-and-secrets](access-and-secrets.md).
