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


NO_ROOM = """
import json, sys
from concurrent.futures import Future
from pathlib import Path
import numpy as np, soundfile
from quran_engine import marks
from quran_engine.process import Engine, OutOfMemoryError, Settings

bundle, work = Path(sys.argv[1]), Path(sys.argv[2])
engine = Engine.load(bundle, work, Settings(precompile=False))
from quran_engine.core import (
    analysis2, analyze_video, ear2, ear3, memguard, pipeline2, quran_timeline, repair, wscore,
)

noise = np.random.default_rng(0).normal(0, 900, 5 * 16_000).astype(np.int16)
audio = work / "noise.flac"
soundfile.write(audio, noise, 16_000, subtype="PCM_16")

# Noise alone asks for neither model, so they are asked here, the way the passes ask.
asks = {
    "third": lambda wav: analysis2._ear3("other", wav)(0.5, 3.0) is not None,
    "second": lambda wav: repair.second_unit_text("other", wav, 0.5, 3.0) is not None,
}
run_wav, heard, asking = pipeline2.run_wav, [], []
def ask_first(wav, **given):
    heard.append(asks[asking[-1]](wav))
    return run_wav(wav, **given)
pipeline2.run_wav = ask_first

def outcome(model):
    asking.append(model)
    heard.clear()
    try:
        engine.process(audio)
    except OutOfMemoryError as error:
        return str(error)
    return "heard" if heard[0] else "went on without"

def failing(module, name, error):
    real = getattr(module, name)
    def fail(*_, **__):
        raise error
    setattr(module, name, fail)
    return lambda: setattr(module, name, real)

said, free = {}, memguard.available_gb
memguard.available_gb = lambda: 2.8  # enough for the recording, not for the model's 2.9
said["no room for the third"] = outcome("third")
memguard.available_gb = free
said["room again"] = outcome("third")
lack, other = RuntimeError("DefaultCPUAllocator: can't allocate memory"), RuntimeError("other")
for model, module, name in (("third", ear3, "_model"), ("second", ear2, "_session")):
    for what, error in (("lack", lack), ("other", other)):
        back = failing(module, name, error)
        said[f"{model}: {what}"] = outcome(model)
        back()

# Everything else that goes on without what failed says so. Nobody stops it here.
told = []
class Listener:
    def begins(self, part): pass
    def within(self, begin, end): pass
    def reached(self, done, total): pass
    def alive(self): pass
    def failed(self, error): told.append(error)

def tells(use, module=None, name=None):
    told.clear()
    back = failing(module, name, lack) if module else lambda: None
    with marks.heard_by(Listener()):
        try:
            use()
        except RuntimeError as error:
            assert error is lack
    back()
    return bool(told) and all(error is lack for error in told)

def fails(*_):
    raise lack

wav = str(work / "other.wav")
soundfile.write(wav, noise, 16_000)
sound = (noise / 32768).astype(np.float32)
whisper, reading = (analyze_video, "whisper_model"), Future()
reading.set_exception(lack)
repair._decoded_in = lambda key, *_: key == "ahead"
repair._PREFETCH["ahead"] = {"fc:0.50-1.50": reading}
quiet = {
    "listening": tells(lambda: quran_timeline.ctc_logprobs(wav), quran_timeline, "get_ctc_model"),
    "second": tells(lambda: ear2.logprobs("other", wav, 250), ear2, "_session"),
    "read ahead": tells(lambda: repair.unit_text("ahead", wav, 0.5, 1.5)),
    "unit": tells(lambda: repair.unit_text("unit", wav, 0.5, 4.5), *whisper),
    "region": tells(lambda: repair.whisper_text("other", wav, 0.5, 3.0), *whisper),
    "whole region": tells(lambda: analyze_video.whisper_read(sound), *whisper),
    "verses": tells(lambda: analyze_video.whisper_verses("other", [(0.5, 3.0)], wav), *whisper),
    "score": tells(lambda: wscore.score(sound, ["x"]), *whisper),
    "a pass": tells(lambda: repair._safe_pass("P", fails, [], [])),
    "the enhanced copy": tells(
        lambda: analysis2.enhance_fill({}, "other", None, wav, None, None, {}),
        analysis2, "_enhance_fill",
    ),
}
said["silent about a lack"] = [name for name, telling in quiet.items() if not telling]
print(json.dumps(said))
"""


@pytest.mark.timeout(1800)
def test_a_lack_of_memory_for_a_model_never_gives_a_weaker_result(
    bundle_folder: Path, tmp_path: Path
) -> None:
    assert run(bundle_folder, tmp_path, "cpu", NO_ROOM) == {
        "no room for the third": "there is no room for the third model just now",
        "room again": "heard",
        "third: lack": "DefaultCPUAllocator: can't allocate memory",
        "third: other": "went on without",
        "second: lack": "DefaultCPUAllocator: can't allocate memory",
        "second: other": "went on without",
        "silent about a lack": [],
    }


@pytest.mark.timeout(1800)
def test_a_gpu_that_is_not_there_is_no_reason_to_run_on_the_cpu(
    bundle_folder: Path, tmp_path: Path
) -> None:
    """The core would go on by itself, ten times slower."""
    torch = pytest.importorskip("torch")
    if torch.cuda.is_available():
        pytest.skip("this machine has one")
    assert "no_gpu" in run(bundle_folder, tmp_path, "gpu")
