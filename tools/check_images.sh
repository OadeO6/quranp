#!/usr/bin/env bash
# Builds the images of our programs, and shows that the one that reads strangers' files works in the
# narrow surroundings it is given: nothing to write to but its scratch folder; and that the CPU
# agent's has all that an engine loads, but for its models.
set -euo pipefail
cd "$(dirname "$0")/.."

for target in backend extract-worker cpu-agent; do
  docker build --quiet --file deploy/images/python.Dockerfile --target "$target" \
    --tag "quranp-check/$target" .
done

scratch=$(docker volume create)
prepared=$(docker volume create)
trap 'docker volume rm "$scratch" "$prepared" >/dev/null' EXIT
docker run --rm --read-only --cap-drop ALL --volume "$scratch:/scratch" --entrypoint python \
  quranp-check/extract-worker -c '
import asyncio, wave
from pathlib import Path
from quranp_extract_worker.make import make
source = Path("/scratch/in.wav")
with wave.open(str(source), "wb") as sound:
    sound.setparams((2, 2, 16000, 0, "NONE", ""))
    # Two channels that cancel each other, which is only noticed where temporary files can be made.
    sound.writeframes(b"".join(
        (n * 97 % 8000).to_bytes(2, "little", signed=True)
        + (-(n * 97 % 8000)).to_bytes(2, "little", signed=True)
        for n in range(48000)
    ))
made = asyncio.run(make(source, Path("/scratch/out.flac"), longest=60))
assert made.warnings == ("stereo_out_of_phase",), made
print("the extract worker works in its image")
'

docker run --rm --entrypoint sh quranp-check/cpu-agent -c 'set -e
python -c "
import ctranslate2, faster_whisper, numba, onnxruntime, torch, transformers
import quranp_cpu_agent.main
"
echo "the CPU agent has its libraries"
'
# Starts of an engine, each with what the one before left in the scratch folder.
for start in compiled kept again; do
  docker run --rm --cap-drop ALL --volume "$prepared:/scratch" --volume "$PWD/engine/tests:/tests:ro" \
    --entrypoint python quranp-check/cpu-agent /tests/compiling_in_the_image.py "$start"
done
