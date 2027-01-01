#!/usr/bin/env bash
# The network, as a shut-in process finds it in the worker's own image. 10.x is the bridge.
set -euo pipefail
cd "$(dirname "$0")/.."
docker build --quiet --file deploy/images/python.Dockerfile --target extract-worker --tag review/extract .
python3 -m http.server 8099 --directory review --bind 0.0.0.0 >/dev/null 2>&1 &
server=$!
trap 'kill $server' EXIT
sleep 1
docker run --rm --init --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --add-host host:host-gateway --volume review-probe:/scratch --workdir /usr --entrypoint python review/extract -c '
import socket
from pathlib import Path
from quranp_extract_worker.shutting_in import shut_in
address = (socket.gethostbyname("host"), 8099)
folder = Path("/scratch/job-1"); folder.mkdir(); (folder / "source").write_text("x")
shut_in(folder / "source", folder)
for name, protocol in (("tcp", 0), ("mptcp", 262)):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM, protocol) as line:
            line.settimeout(5)
            line.connect(address)
            line.sendall(b"GET /probe_image.sh HTTP/1.0\r\n\r\n")
            print(name, "ANSWERED:", line.recv(15))
    except OSError as error:
        print(name, "refused:", error)
'
