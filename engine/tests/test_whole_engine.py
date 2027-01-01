"""The real engine behind `process`, on a CPU. It needs the bundle and the speech libraries: `just
check-engine-whole`. Over recitation it runs in the caption gate, as recordings stay out of git.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.bundle, pytest.mark.core]

RUN = """
import json, os, sys
from pathlib import Path
import numpy as np, soundfile
os.environ["QURAN_TAIL"] = "0"  # somebody's leftover
from quran_engine.process import CancelledError, Device, Engine, NoGpuError, Settings

bundle, work, device = Path(sys.argv[1]), Path(sys.argv[2]), Device(sys.argv[3])
try:
    engine = Engine.load(bundle, work, Settings(device=device, precompile=False))
except NoGpuError as error:
    print(json.dumps({"no_gpu": str(error)}))
    sys.exit()
audio = work / "noise.flac"
noise = np.random.default_rng(0).normal(0, 900, 5 * 16_000).astype(np.int16)
soundfile.write(audio, noise, 16_000, subtype="PCM_16")

told = []
asked = iter([False] * 3)
try:
    engine.process(audio, cancel=lambda: next(asked, True))
except CancelledError:
    told.append("cancelled")
processed = engine.process(audio, on_progress=lambda mark: told.append(mark.doing))
print(json.dumps({
    "told": told,
    "duration": processed.recitation.duration,
    "captions": len(processed.recitation.captions),
    "timings": sorted(processed.timings),
    "left": sorted(path.name for path in (work / "recording").iterdir()),
    "leftover": os.environ.get("QURAN_TAIL"),
}))
"""


def run(bundle: Path, work: Path, device: str, program: str = RUN) -> dict[str, object]:
    call = [sys.executable, "-c", program, str(bundle), str(work), device]
    said = subprocess.run(call, capture_output=True, text=True, check=False)  # noqa: S603  # our own
    assert said.returncode == 0, said.stderr[-3000:]
    answer: dict[str, object] = json.loads(said.stdout.splitlines()[-1])
    return answer


@pytest.mark.timeout(1800)
def test_noise_goes_through_the_whole_engine(bundle_folder: Path, tmp_path: Path) -> None:
    said = run(bundle_folder, tmp_path, "cpu")
    told = said["told"]
    assert isinstance(told, list)
    parts = list(dict.fromkeys(told))  # how many marks a part has depends on the machine
    assert parts == ["cancelled", "listening", "repairing", "placing_captions"]
    assert (said["duration"], said["captions"]) == (5.0, 0)
    assert said["timings"] == ["listening", "placing_captions", "repairing"]
    # Nothing of a recording stays, and nothing of the environment gets in.
    assert (said["left"], said["leftover"]) == ([], None)


STATE = """
import hashlib, json, os, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np, soundfile
from quran_engine.process import CancelledError, Engine, Part, Settings

bundle, work = Path(sys.argv[1]), Path(sys.argv[2])
engine = Engine.load(bundle, work, Settings(precompile=False))
from quran_engine.core import analysis2, pipeline2, repair

noise = np.random.default_rng(0).normal(0, 900, 300 * 16_000).astype(np.int16)
audio, wav = work / "noise.flac", work / "recording/other.wav"
soundfile.write(audio, noise[:80_000], 16_000, subtype="PCM_16")
key = hashlib.sha1((noise[:80_000] / 32768).astype(np.float32).tobytes()).hexdigest()[:32]

def kept():  # wherever a module of the core keeps something of this recording
    return sorted(
        f"{name.rsplit('.', 1)[-1]}.{variable}"
        for name, module in list(sys.modules.items()) if name.startswith("quran_engine.core.")
        for variable, value in list(vars(module).items())
        if isinstance(value, (dict, set)) and any(key in str(entry) for entry in list(value))
    )

seen, told, asked = [], [], []
def cancel():
    if told and told[-1] is Part.REPAIRING:
        asked.append(1)
        seen.extend(kept())
        # As if the third model had already listened for most of its time.
        analysis2._EAR3_USED[key] = 230.0
        repair._UCACHE[key] = {"0.00-1.00": "heard before"}
    return len(asked) > 12
try:
    engine.process(audio, cancel=cancel, on_progress=lambda mark: told.append(mark.doing))
except CancelledError:
    told.append("cancelled")
after = kept()

# On a GPU helpers work beside the main model. When it is stopped, they end too, before the folder
# is emptied.
soundfile.write(wav, noise, 16_000)
os.environ["QURAN_CTC_DEVICE"] = "cuda"
# What they read ahead isn't read on behind the next recording.
reading = ThreadPoolExecutor(2)
ahead = [reading.submit(time.sleep, 0.5) for _ in range(20)]
time.sleep(0.1)
repair._PREFETCH["other"] = dict(enumerate(ahead))
engine._core.forget()
read_on = [read for read in ahead if not read.done()]
reading.shutdown()

soundfile.write(wav, noise, 16_000)
before = set(threading.enumerate())
pipeline2._alongside("other", str(wav), soundfile.info(wav)).end()
print(json.dumps({
    "told": told[-1], "seen": sorted(set(seen)), "after": after, "read_on": len(read_on),
    "helpers": [thread.name for thread in set(threading.enumerate()) - before],
    "written": [str(path) for path in (work / "recording").rglob("*.npy")],
}))
"""


@pytest.mark.timeout(1800)
def test_a_stopped_recording_leaves_nothing_that_changes_the_next_try(
    bundle_folder: Path, tmp_path: Path
) -> None:
    said = run(bundle_folder, tmp_path, "cpu", STATE)
    assert said["told"] == "cancelled"
    seen = said["seen"]
    assert isinstance(seen, list)
    assert {"analysis2._EAR3_DUR", "analysis2._EAR3_USED", "repair._UCACHE"} <= set(seen)
    assert said["after"] == []
    assert (said["helpers"], said["written"], said["read_on"]) == ([], [], 0)


@pytest.mark.timeout(1800)
def test_a_gpu_that_is_not_there_is_no_reason_to_run_on_the_cpu(
    bundle_folder: Path, tmp_path: Path
) -> None:
    """The core would go on by itself, ten times slower."""
    torch = pytest.importorskip("torch")
    if torch.cuda.is_available():
        pytest.skip("this machine has one")
    assert "no_gpu" in run(bundle_folder, tmp_path, "gpu")
