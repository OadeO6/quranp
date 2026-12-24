#!/usr/bin/env bash
# Copies jobline/ to an empty folder and works on it there, which shows two things:
#
#   * the generated code is what the contracts generate today;
#   * Jobline needs nothing outside its folder, so it can leave as it is.
#
# Run: uv run tools/check_jobline_alone.sh
set -euo pipefail
cd "$(dirname "$0")/.."

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# What git has or would add, twice: once to compare with, once to work in.
mapfile -d '' files < <(git ls-files -z --cached --others --exclude-standard -- jobline)
for copy in as-it-is alone; do
  mkdir "$work/$copy"
  for file in "${files[@]}"; do
    [[ -e "$file" ]] && printf '%s\0' "$file"
  done | tar --create --null --files-from=- | tar --extract --directory="$work/$copy"
done
alone="$work/alone/jobline"

"$alone/codegen.sh"
if ! diff --recursive --brief "$work/as-it-is" "$work/alone"; then
  echo "generated code is out of date with the contracts: run just codegen" >&2
  exit 1
fi

(cd "$alone/server" && go build ./... && go vet ./...)

# The libraries are imported from the copy, not from the workspace's installation.
PYTHONPATH=$(printf '%s:' "$alone"/python/*/src)
export PYTHONPATH PYTHONDONTWRITEBYTECODE=1
for package in "$alone"/python/*/; do
  (cd "$package" && python -m pytest -q --import-mode=importlib -p no:cacheprovider)
done
echo "jobline stands alone, and its generated code is up to date"
