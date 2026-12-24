# Every common command. `just` alone lists them.
# CI runs the same `check-…` recipes, so what passes here passes there.

set shell := ["bash", "-euo", "pipefail", "-c"]

# Never resolve versions again on the way: a stale uv.lock is an error here, as in CI.
export UV_LOCKED := "1"

# Images say which commit they were built from.
export BUILD := `git rev-parse --short HEAD`

compose := "docker compose -f dev/compose.yml"
golangci := "go tool -modfile=tools/go.mod golangci-lint"

_default:
    @{{ just_executable() }} --list --unsorted

# Install everything a fresh clone needs, at the versions the repository pins
setup:
    tools/setup.sh {{ quote(just_executable()) }}

# Start everything on this machine and wait until it is ready
dev:
    {{ compose }} up --detach --wait postgres storage
    {{ compose }} run --rm storage-bucket
    {{ compose }} build
    {{ compose }} run --rm jobline-prepare
    {{ compose }} up --detach --wait

# Stop it; the local data stays
dev-down:
    {{ compose }} down

# Stop it and delete the local data
dev-reset:
    {{ compose }} down --volumes

# Everything CI runs
[parallel]
check: check-repository check-jobline

# Tools, scripts, workflows, borders and docs
[parallel]
check-repository: _lint-python _types-tools _test-tools _lint-scripts _borders _docs _compose

# Jobline: its contracts, server and Python libraries
[parallel]
check-jobline: _lint-python _jobline-lint _jobline-server _jobline-python _jobline-alone

# Generate code again after changing a contract
codegen:
    uv run jobline/codegen.sh

# Format the code and fix what the linters can fix
fmt:
    uv run ruff format
    uv run ruff check --fix
    cd jobline/server && {{ golangci }} fmt && {{ golangci }} run --fix

_lint-python:
    uv run ruff format --check
    uv run ruff check

_types-tools:
    uv run mypy tools

_test-tools:
    uv run pytest -q tools

_lint-scripts:
    uv run shellcheck tools/*.sh jobline/*.sh
    "$(go -C tools tool -n actionlint)" -shellcheck "$(uv run which shellcheck)"

_borders:
    uv run tools/check_borders.py

_docs:
    uv run docs/check.py

_compose:
    {{ compose }} config --quiet

_jobline-lint:
    cd jobline/server && {{ golangci }} run --allow-serial-runners

_jobline-server:
    cd jobline/server && go test -race ./...

_jobline-python:
    for package in jobline/python/*/; do uv run mypy "$package"; done
    uv run pytest -q --numprocesses 3 jobline/python/*/

_jobline-alone:
    uv run tools/check_jobline_alone.sh
