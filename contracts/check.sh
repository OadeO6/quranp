#!/usr/bin/env bash
# Fails if the models in quranp-contracts aren't the ones their schemas make.
set -euo pipefail
cd "$(dirname "$0")"
made=$(mktemp -d)
trap 'rm -r "$made"' EXIT
cp -R codegen.sh jobs result python "$made/"
uv run "$made/codegen.sh"
diff -r --exclude=__pycache__ "$made/python/quranp-contracts/src" python/quranp-contracts/src || {
  echo "the models differ from their schemas: run just codegen" >&2
  exit 1
}
