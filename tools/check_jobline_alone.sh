#!/usr/bin/env bash
# Copies jobline/ to an empty folder and works on it there, which shows two things:
#
#   * the generated code is what the contracts generate today;
#   * Jobline needs nothing outside its folder, so it can leave as it is.
#
# Run: uv run tools/check_jobline_alone.sh
set -euo pipefail
cd "$(dirname "$0")/.."

alone=$(mktemp -d)
trap 'rm -rf "$alone"' EXIT

# What git has or would add, so that build output doesn't come along.
git ls-files -z --cached --others --exclude-standard -- jobline |
  while IFS= read -r -d '' file; do [[ -e "$file" ]] && printf '%s\0' "$file"; done |
  tar --create --null --files-from=- | tar --extract --directory="$alone"

"$alone/jobline/codegen.sh"
if ! diff --recursive --brief --exclude=__pycache__ --exclude=.mypy_cache --exclude=.pytest_cache \
  "$alone/jobline" jobline; then
  echo "generated code is out of date with the contracts: run just codegen" >&2
  exit 1
fi

(cd "$alone/jobline/server" && go build ./... && go vet ./...)

# The libraries are imported from the copy, not from the workspace's installation.
PYTHONPATH=$(printf '%s:' "$alone"/jobline/python/*/src)
export PYTHONPATH
for package in "$alone"/jobline/python/*/; do
  (cd "$package" && python -m pytest -q --import-mode=importlib -p no:cacheprovider)
done
echo "jobline stands alone, and its generated code is up to date"
