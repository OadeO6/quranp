#!/usr/bin/env bash
# Fails when the public API lost something that clients of another commit use.
# Usage: tools/check_api_compatible.sh <commit or branch>
set -euo pipefail
cd "$(dirname "$0")/.."

description=contracts/api/openapi.json
if ! git cat-file -e "$1^{commit}" 2>/dev/null; then
  echo "there is no commit $1 to compare with" >&2
  exit 1
fi
if ! git cat-file -e "$1:$description" 2>/dev/null; then
  echo "$1 has no public API yet, so nothing can break"
  exit 0
fi
before=$(mktemp)
trap 'rm -f "$before"' EXIT
git show "$1:$description" >"$before"
"$(go -C tools/oasdiff tool -n oasdiff)" breaking --fail-on WARN \
  --severity-levels tools/oasdiff/severity-levels.txt "$before" "$description"
