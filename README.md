# quranp

A system that takes a video or audio file, finds the Quran recitation in it, and returns timed captions with a translation. What it is and why it is built this way: [docs/](docs/README.md), the main source of truth.

## Start

You need Linux or macOS with [uv](https://docs.astral.sh/uv/), [Go](https://go.dev/dl/) 1.21 or newer (it fetches the exact version by itself), Docker with Compose, **ffmpeg 6.1.1** (the one Ubuntu 24.04 has; the checks of the engine, the workers and all systems together need it), and `just`:

```
uv tool install rust-just==1.60.0
just setup      # installs every other tool at its pinned version
just dev        # starts everything on this machine
just check      # everything CI runs
```

If `just` stops with an unknown attribute, it is older than the pinned version: run the first line again with `--force`.

`just` alone lists the other commands. Everything `just dev` starts listens on `127.0.0.1` only:

| port | what |
|---|---|
| 18200 | the backend: the public API, `/healthz`, `/readyz`, and `/docs`, a page to try every call |
| 18201 | Postgres, with the databases `quranp` and `jobline` |
| 18202 | object storage (SeaweedFS, S3 API) |
| 18203 | Jobline: `/healthz`, `/readyz`, `/metrics` and its API |
| 18205 | Grafana, with `just dev-observed`: the dashboard, and every log line and trace |
| 18206, 18207 | where programs send traces (OpenTelemetry over HTTP) and Docker sends logs, with `just dev-observed` |

The development keys: `qo_dev_operator_it_protects_nothing_at_all` for an operator, `jl_dev_backend` for a client of Jobline. A first look:

```
curl -s -H 'Authorization: Bearer qo_dev_operator_it_protects_nothing_at_all' http://127.0.0.1:18200/readyz
curl -s -H 'Authorization: Bearer qo_dev_operator_it_protects_nothing_at_all' -H 'Content-Type: application/json' \
  -d '{"say": "salaam"}' http://127.0.0.1:18200/v1/ops/echo
```

**Requests need the engine's bundle**, a folder of 4 GB with its models and texts that isn't in the repository ([docs/engine.md](docs/engine.md)). Name it before you start. **Until the CPU agent is built, a request ends with `cpu_unavailable`** after about two minutes, because nobody does the processing yet:

```
export QURAN_ENGINE_BUNDLE=~/quranp-bundle
just dev
uv run quranp process recitation.mp4 --mode cpu --source yusuf_ali -o captions.json
```

`uv run quranp --help` shows its other commands. Set `QURANP_KEY` to the operator's key to act as one.

## Then read

* [AGENTS.md](AGENTS.md): the rules and commands, for people and coding agents.
* [docs/repository.md](docs/repository.md): what lives where, and the borders.
* [docs/milestones.md](docs/milestones.md): what is being built now.
