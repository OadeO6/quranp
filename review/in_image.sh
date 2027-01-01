#!/usr/bin/env bash
# The extract worker's own image, started as dev/compose.yml does: what a taken-over decoder sees.
set -euo pipefail
cd "$(dirname "$0")/.."
docker build --quiet --file deploy/images/python.Dockerfile --target extract-worker --tag review/extract .
docker run --rm --init --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --volume review-scratch:/scratch --entrypoint python --env S3_SECRET_KEY=THE-SECRET-KEY \
  review/extract -c '
import asyncio, os, wave
from pathlib import Path
print("the program starts in", os.getcwd())
for name in ("job-mine", "job-other", "tools"):
    Path("/scratch", name).mkdir()
Path("/scratch/job-other/source").write_text("ANOTHER-USERS-RECORDING")
mine = Path("/scratch/job-mine")
with wave.open(str(mine / "source"), "wb") as sound:
    sound.setparams((1, 2, 16000, 0, "NONE", ""))
    sound.writeframes(b"".join((n * 97 % 8000).to_bytes(2, "little") for n in range(48000)))
fake = Path("/scratch/tools/ffmpeg")
fake.write_text("""#!/bin/bash
{ cat /scratch/job-other/source; echo; tr "\\0" "\\n" </proc/%d/environ; cat /etc/hostname; echo looked; } >>/scratch/job-mine/seen 2>&1
exec /usr/bin/ffmpeg "$@"
""" % os.getpid())
fake.chmod(0o755)
os.environ["PATH"] = "/scratch/tools:" + os.environ["PATH"]
from quranp_extract_worker.make import make
print(asyncio.run(make(mine / "source", mine / "sound.flac", longest=60)))
seen = (mine / "seen").read_text()
print("SEEN", seen[:600])
print("another recording:", "ANOTHER-USERS-RECORDING" in seen, " the key:", "THE-SECRET-KEY" in seen)
assert "ANOTHER-USERS-RECORDING" not in seen and "THE-SECRET-KEY" not in seen
'
