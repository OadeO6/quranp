# Every common command. `just` alone lists them.
# CI runs the same `check-…` recipes, so what passes here passes there.

set shell := ["bash", "-euo", "pipefail", "-c"]

# Never resolve versions again on the way: a stale uv.lock is an error here, as in CI.
export UV_LOCKED := "1"

compose := "docker compose -f dev/compose.yml"

_default:
    @{{ just_executable() }} --list --unsorted

# Install everything a fresh clone needs, at the versions the repository pins
setup:
    tools/setup.sh {{ quote(just_executable()) }}

# Start everything on this machine and wait until it is ready
dev:
    {{ compose }} up --detach --wait postgres storage
    {{ compose }} run --rm storage-bucket

# Stop it; the local data stays
dev-down:
    {{ compose }} down

# Stop it and delete the local data
dev-reset:
    {{ compose }} down --volumes

# Everything CI runs
[parallel]
check: check-repository

# Tools, scripts, workflows, borders and docs
[parallel]
check-repository: _lint-python _types-tools _test-tools _lint-scripts _borders _docs _compose

# Format the code and fix what the linters can fix
fmt:
    uv run ruff format
    uv run ruff check --fix

_lint-python:
    uv run ruff format --check
    uv run ruff check

_types-tools:
    uv run mypy tools

_test-tools:
    uv run pytest -q tools

_lint-scripts:
    uv run shellcheck tools/*.sh
    "$(go -C tools tool -n actionlint)" -shellcheck "$(uv run which shellcheck)"

_borders:
    uv run tools/check_borders.py

_docs:
    uv run docs/check.py

_compose:
    {{ compose }} config --quiet
