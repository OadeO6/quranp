#!/usr/bin/env bash
# Prepares a fresh clone. Usage: tools/setup.sh <path of the running just>
#
# The Python tools come from uv.lock and the Go tools from the go.mod files in tools/ and
# jobline/server/tools/go.mod, so only uv, Go, Docker and just have to be on the
# machine already. Go fetches the exact toolchain go.mod names by itself.
set -euo pipefail
cd "$(dirname "$0")/.."

fail() {
  echo "setup: $*" >&2
  exit 1
}

for program in uv go docker; do
  command -v "$program" >/dev/null || fail "$program is missing; see README.md"
done
docker compose version >/dev/null 2>&1 || fail "the docker compose plugin is missing"
docker info >/dev/null 2>&1 || fail "docker is not running, or this user may not use it"

uv sync --locked --all-packages

pinned_just=$(uv run --locked just --version)
running_just=$("${1:-just}" --version)
if [[ "$running_just" != "$pinned_just" ]]; then
  fail "this is $running_just, the repository pins $pinned_just;" \
    "run: uv tool install --force rust-just==${pinned_just#just }"
fi

# The Go tools, built once into Go's cache.
tools/fetch.sh go tools tools/oasdiff jobline/server/tools

uv run --locked pre-commit install

echo "setup: ready. Next: just dev"
