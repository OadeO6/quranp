#!/usr/bin/env bash
# The reviewer's experiments. Each prints what happened; only `whole` is the repository's own check.
set -euo pipefail
cd "$(dirname "$0")/../.."
must_fail() { if tools/check_images.sh; then echo "REVIEW: the check passed"; exit 1; else echo "REVIEW: the check failed, as it should"; fi; }
# A guess at what else the image needs, so that the rest can be tried; `error` is the image as it is.
[ "$1" = error ] || sed -i 's/ g++ openssl / g++ openssl libpython3-dev /' deploy/images/python.Dockerfile
case "$1" in
  whole) tools/check_images.sh ;;
  no-openssl) sed -i 's/ g++ openssl / g++ /' deploy/images/python.Dockerfile; git diff --stat; must_fail ;;
  no-compiler) sed -i 's/ g++ openssl / openssl /' deploy/images/python.Dockerfile; git diff --stat; must_fail ;;
  not-kept)
    sed -i 's|^for start in compiled kept; do|&\n  [ "$start" = kept ] \&\& docker run --rm --volume "$prepared:/scratch" --entrypoint rm quranp-check/cpu-agent -rf /scratch/engine-1/prepared|' tools/check_images.sh
    git diff; must_fail ;;
  *)
    docker build --quiet --file deploy/images/python.Dockerfile --target cpu-agent --tag agent .
    volume=$(docker volume create)
    # As in dev/bundle.yml.
    docker run --rm --init --cap-drop ALL --security-opt no-new-privileges:true \
      --volume "$volume:/scratch" --volume "$PWD/checks/review:/review:ro" \
      --entrypoint python agent /review/try_it.py "$1" ;;
esac
