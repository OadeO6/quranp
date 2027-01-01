# Every common command. `just` alone lists them.
# CI runs the same `check-…` recipes, so what passes here passes there.

set shell := ["bash", "-euo", "pipefail", "-c"]

# Never resolve versions again on the way: a stale uv.lock is an error here, as in CI.
export UV_LOCKED := "1"

# Images say which commit they were built from.
export BUILD := `git rev-parse --short HEAD`

# With the engine's bundle, if QURAN_ENGINE_BUNDLE names its folder.
bundle := if env("QURAN_ENGINE_BUNDLE", "") == "" { "" } else { " -f dev/bundle.yml" }
compose := "docker compose -f dev/compose.yml" + bundle
observed := compose + " -f dev/observability.yml"
golangci := "go tool -modfile=tools/go.mod golangci-lint"

# The engine whole, with 1.6 GB of speech libraries, has an environment of its own.
engine_env := justfile_directory() / ".venv-engine"

# Builds Jobline once for all processes of a test run; each would build it for itself.
with_jobline := """
  built=$(mktemp -d); trap 'rm -r "$built"' EXIT
  (cd jobline/server && go build -o "$built/jobline" ./cmd/jobline)
  JOBLINE_PROGRAM="$built/jobline" \\
"""

_default:
    @{{ just_executable() }} --list --unsorted

# Install everything a fresh clone needs, at the versions the repository pins
setup:
    tools/setup.sh {{ quote(just_executable()) }}

# Start everything on this machine and wait until it is ready
dev: (_start compose)

# The same with Grafana: logs, metrics and traces of all programs, on port 18205
dev-observed: (_start observed)

_start compose:
    {{ compose }} up --detach --wait postgres storage
    {{ compose }} run --rm storage-bucket
    {{ compose }} build
    {{ compose }} run --rm --no-deps jobline-prepare
    {{ compose }} run --rm --no-deps backend-prepare
    {{ compose }} up --detach --wait --remove-orphans

# Stop it; the local data stays
dev-down:
    {{ observed }} down

# Stop it and delete the local data
dev-reset:
    {{ observed }} down --volumes

# Everything CI runs. One part after another: each uses the whole machine already
check: check-repository check-contracts check-engine check-jobline check-backend check-processor check-cli check-images check-together

# Tools, scripts, workflows, borders and docs
[parallel]
check-repository: _lint-python _types-tools _test-tools _lint-scripts _borders _docs _compose

# What our systems tell each other: the examples, and the code made from the schemas
check-contracts: _lint-python
    contracts/check.sh
    uv run mypy contracts
    uv run pytest -q contracts

# The engine's light parts and the manifest of its bundle; no models needed
check-engine: _lint-python
    uv run mypy engine/src engine/tests
    uv run pytest -q --numprocesses 2 -m "not bundle" engine

# Install the engine whole, in .venv-engine
setup-engine:
    UV_PROJECT_ENVIRONMENT={{ engine_env }} uv sync --locked --package quran-engine --extra process-cpu --group dev

# What needs the models and texts too, from the folder in QURAN_ENGINE_BUNDLE; checks/tests_on_modal.py runs it at Modal
check-engine-whole: setup-engine
    test -d "${QURAN_ENGINE_BUNDLE:?set it to the folder of the model bundle}"
    # Longer than usual, because reading 4 GB on a busy machine takes minutes.
    HF_HUB_OFFLINE=1 {{ engine_env }}/bin/python -m pytest -q --timeout=1800 -m bundle engine

# Jobline: its contracts, server and Python libraries
check-jobline: _jobline-quick _jobline-server _jobline-python

[parallel]
_jobline-quick: _lint-python _jobline-lint _jobline-alone _jobline-types

# The backend: its borders, its tests and its public API
[parallel]
check-backend: _lint-python _backend-borders _backend-types _backend-tests _backend-api _workers

# The processor: the CPU agent, with an engine that only pretends
check-processor: _lint-python
    uv run mypy processor/cpu-agent
    uv run pytest -q --numprocesses 3 processor

# The `quranp` command
check-cli: _lint-python
    uv run mypy cli
    uv run pytest -q cli

# All systems together: the whole path, outages, and killing every program at random
check-together: _lint-python
    uv run mypy tests
    {{ with_jobline }} uv run pytest -q --numprocesses 3 --dist loadfile tests

# Build the images of our programs, and try the extract worker in its own
check-images:
    tools/check_images.sh

# Fail if the public API lost something its clients use, compared with another commit
check-api-compatible base="origin/main":
    tools/check_api_compatible.sh {{ quote(base) }}

# The upload checks against the store that the five S3_ settings in the environment name
check-real-storage:
    test -n "${S3_ENDPOINT:?set the five S3_ settings}"
    uv run pytest -q backend/requests/tests/test_storage.py

# Generate code and descriptions again after changing a contract or the public API
codegen:
    uv run jobline/codegen.sh
    uv run contracts/codegen.sh
    uv run quranp-backend openapi > contracts/api/openapi.json

# Format the code and fix what the linters can fix
fmt:
    uv run ruff format
    uv run ruff check --fix
    cd jobline/server && {{ golangci }} fmt && {{ golangci }} run --fix

_lint-python:
    uv run ruff format --check
    uv run ruff check

_types-tools:
    uv run mypy tools checks

_test-tools:
    uv run pytest -q tools

_lint-scripts:
    uv run shellcheck tools/*.sh jobline/*.sh contracts/*.sh
    "$(go -C tools tool -n actionlint)" -shellcheck "$(uv run which shellcheck)"

_borders:
    uv run tools/check_borders.py

_docs:
    uv run docs/check.py

_compose:
    {{ compose }} config --quiet
    {{ observed }} config --quiet

_jobline-lint:
    cd jobline/server && {{ golangci }} run --allow-serial-runners

_jobline-server:
    cd jobline/server && go test -race -timeout 45m ./...

_jobline-python:
    {{ with_jobline }} uv run pytest -q --numprocesses 3 jobline/python/*/

_jobline-types:
    for package in jobline/python/*/; do uv run mypy "$package"; done

_jobline-alone:
    uv run tools/check_jobline_alone.sh

_backend-borders:
    cd backend/requests && uv run lint-imports --no-logo

_backend-types:
    uv run mypy backend/requests

_backend-tests:
    uv run pytest -q --numprocesses 3 backend/requests

_workers:
    uv run mypy libraries/worker-kit backend/extract-worker
    uv run pytest -q libraries backend/extract-worker

_backend-api:
    uv run quranp-backend openapi | diff - contracts/api/openapi.json \
      || { echo "the public API differs from contracts/api/openapi.json: run just codegen" >&2; exit 1; }
