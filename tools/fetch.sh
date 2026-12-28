#!/usr/bin/env bash
# Downloads what the checks need, and tries again when the network hiccups.
# Usage: tools/fetch.sh go <module folder>...   the modules, and the Go tools they name, built
#        tools/fetch.sh images                  the images the tests start
#        tools/fetch.sh ffmpeg                  ffmpeg, on a CI machine
#
# Without it one lost connection in the middle of a check fails the whole check. Everything is
# pinned elsewhere: in the go.mod and go.sum files, dev/compose.yml and uv.lock.
set -euo pipefail
cd "$(dirname "$0")/.."

# What waits before each new try, in seconds.
read -ra waits <<<"${FETCH_WAITS:-2 10 30}"

try_again() {
  local wait
  for wait in "${waits[@]}"; do
    "$@" && return
    echo "fetch: '$*' failed; again in $wait s" >&2
    sleep "$wait"
  done
  "$@"
}

fetch_go() {
  local module tools tool
  for module in "$@"; do
    try_again go -C "$module" mod download
    # Assigned first: in the head of a for loop, bash would ignore a failure.
    tools=$(go -C "$module" list tool)
    for tool in $tools; do
      # Builds the tool into Go's cache, so that no later command is slow.
      try_again go -C "$module" tool -n "$tool" >/dev/null
    done
  done
}

fetch_images() {
  local cleaner
  try_again docker compose -f dev/compose.yml pull --quiet postgres storage
  # What testcontainers starts beside them, to clean up after a killed test.
  cleaner=$(uv run --locked python -c \
    "from testcontainers.core.config import testcontainers_config as c; print(c.ryuk_image)")
  try_again docker pull --quiet "$cleaner"
}

fetch_ffmpeg() {
  try_again sudo apt-get update --quiet
  try_again sudo apt-get install --yes --quiet --no-install-recommends ffmpeg
}

what=${1:-}
shift || true
case "$what" in
  go) fetch_go "$@" ;;
  images) fetch_images ;;
  ffmpeg) fetch_ffmpeg ;;
  *)
    echo "usage: tools/fetch.sh go <module folder>... | images | ffmpeg" >&2
    exit 2
    ;;
esac
