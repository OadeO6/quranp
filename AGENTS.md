# Working in this repository

For people and coding agents. The design is in [docs/](docs/README.md), the main source of truth; this page only says how to work here.

## Commands

| | |
|---|---|
| `just setup` | once per clone: tools at their pinned versions, git hooks |
| `just dev`, `just dev-down`, `just dev-reset` | start, stop, and stop and delete the local data |
| `just dev-observed` | start with Grafana: logs, metrics and traces on port 18205 |
| `just check` | everything CI runs; it must pass before a commit |
| `just check-repository`, `check-contracts`, `check-engine`, `check-jobline`, `check-backend`, `check-processor`, `check-cli`, `check-images`, `check-together` | one part of it |
| `just check-engine-whole` | what needs the engine's models: name their folder in `QURAN_ENGINE_BUNDLE` |
| `just codegen` | after changing a contract (Jobline's or ours in `contracts/`), Jobline's SQL or the public API |
| `just fmt` | format, and fix what the linters can |

On a slow machine, start one Postgres 18 yourself and set `TEST_POSTGRES=postgresql://user:password@127.0.0.1:port`: the backend's and Jobline's tests then use it instead of starting their own each time. Start it with `fsync=off` and `max_connections=300`. Each test drops its database, and each run those of runs that were killed.

## Borders

* **`jobline/` knows nothing outside itself.** No import, no path, not even the host project's name (`tools/check_borders.py`). It will move to a repository of its own unchanged.
* **In the backend, a module is reached only through its `service.py`**, `platform/` knows no module, and HTTP stays in `api/` (import-linter, in `backend/requests/pyproject.toml`). A new module is added to the lists there.
* **`quran_engine.core` is used only inside `quran_engine`**, and is changed only under the caption gate ([docs/engine.md](docs/engine.md)).
* **A service owns its transaction; a store never commits; no network call inside a transaction.**
* **A folder or module appears with its first real code**, never ahead of it.

The full layout, and where we abstract and where we don't: [docs/repository.md](docs/repository.md).

## Changing something

* **The design is an evolving baseline.** When code shows a better way than the docs, change the code, the docs and add a line in [docs/decisions.md](docs/decisions.md) in the same commit, with the reason. Never let the code quietly differ from the docs.
* **Owner decisions** are changed only by the owner. Anything about money, product behaviour or risk goes to the owner.
* **A test must be able to fail.** For every guarantee there is a test that breaks when the guarantee does.
* **No ignored error, lint or type complaint** without its reason written beside it. No `TODO` without an entry in the docs.
* **Versions are pinned here, not on your machine:** Python tools in `pyproject.toml` and `uv.lock`, Go tools in the `go.mod` files of `tools/` and `jobline/server/tools/`, images in `dev/compose.yml`, actions by commit.

## Finishing a part, and a session

Both are the owner's standing instructions (2026-12-28; how a part is checked: 2026-12-31, [0108](docs/decisions.md#scope-and-way-of-working)).

* **While you build, run only the tests of what you changed.** Whole suites run on GitHub's CI, each once before the commit: put the part on a branch `ci/<track>-<what>`, assembled in a separate worktree with explicit paths. Look at what goes out before every push. `gh run watch` and `gh run view --log-failed` show the results.
* **A part is done when CI has passed and an isolated subagent with a fresh context has reviewed it once.** Give it the part's paths, its docs and the rules of the machine, and leave out what you believe or claim about it. It reads the change, runs the part's tests once, tries to break the part's guarantees, and judges from the code, the docs and its own results. Fix every real finding and check each fix with its own test; only large fixes need a second round. Then commit.
* **A finding is real if it breaks a written guarantee or makes a test fail.** Other ideas go to [docs/not-now.md](docs/not-now.md).
* **Count, don't time.** A test that counts pages or statements shows that a cost doesn't grow; no campaigns of measuring by the clock.
* **Hand over to a fresh session at a clean point once your context has grown large:** when a part is committed, or a long wait begins. Start nothing new. Bring the milestone's log in `docs/notes/` up to date, so that the next session needs nothing else: what is committed; what is written and not committed, and why; every process still queued or running, with its ID and what it waits for; open items and decisions; the exact next steps. Stop every process of yours that the log doesn't name.

## Never

* Commit secrets, models or recordings. Secrets come from the environment or an untracked `.env`.
* `git add -A`, `git add .` or `git clean`: name the paths you commit.
* Push, add a remote or publish anything, unless the owner asked for it. Allowed for the building sessions: their own milestone branch and `ci/` branches, never `main`. Never delete a branch you didn't make.
* Edit `origin-docs/`: it is the record as it stood on 2026-12-23.
