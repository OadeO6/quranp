# A reviewer's throwaway script, on a branch that is never merged.
# ruff: noqa: ANN001, ANN002, ANN201, ANN202, BLE001, PLC0415, S603, SLF001, TID251
"""Start an engine's main model as `_LoadedCore` does, and look at what the next start finds."""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path("/scratch")
BUNDLE = ROOT / "bundle"


def make_bundle():
    import torch
    from transformers import Wav2Vec2Config, Wav2Vec2ForCTC

    torch.manual_seed(0)
    small = Wav2Vec2Config(
        vocab_size=8,
        hidden_size=32,
        num_hidden_layers=2,
        num_attention_heads=2,
        intermediate_size=64,
        conv_dim=(32,) * 7,
        num_conv_pos_embeddings=16,
        num_conv_pos_embedding_groups=2,
        do_stable_layer_norm=True,
        feat_extract_norm="layer",
    )
    Wav2Vec2ForCTC(small).save_pretrained(BUNDLE / "models/w2v-quran-large")
    (BUNDLE / "quran.json").write_text("{}")


def start(name, longer):
    """The lines of `_LoadedCore.__init__` that matter to the main model, in its order."""
    from quran_engine import places
    from quran_engine.process import Settings, _set_environment

    work = ROOT / name
    scratch = work / "recording"
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    _set_environment(Settings(), prepared=work / "prepared")
    tempfile.tempdir = str(scratch)
    places.use(data=BUNDLE, work=scratch)
    import numpy as np
    import soundfile
    import torch

    from quran_engine.core import quran_timeline as qt

    def listen(seconds):
        wav = scratch / "noise.wav"
        noise = np.random.default_rng(0).normal(0, 0.01, int(seconds * 16000))
        soundfile.write(wav, noise, 16000)
        began = time.monotonic()
        qt.ctc_logprobs(str(wav))
        c = torch._dynamo.utils.counters
        print(
            f"RESULT {name} {seconds} s of sound: took {time.monotonic() - began:.1f} s,"
            f" compiled={qt._CTC[0] is not qt._EAGER[0]}"
            f" aot={dict(c['aot_autograd'])} stats={dict(c['stats'])}"
            f" breaks={len(c['graph_break'])}",
            flush=True,
        )

    def whole_error(seconds):
        """What the core says of a failure is cut after 120 characters."""
        listen(seconds)
        if qt._CTC[0] is qt._EAGER[0]:
            model = torch.compile(qt._EAGER[0], dynamic=True)
            try:
                with torch.inference_mode():
                    model(torch.zeros(1, int(seconds * 16000)))
            except Exception as error:
                print("WHOLE ERROR", str(error)[-1500:], flush=True)
            qt._CTC[0] = torch.compile(qt._EAGER[0], dynamic=True)

    whole_error(3)
    if "emptied" in name:
        for left in scratch.iterdir():  # `forget`
            shutil.rmtree(left) if left.is_dir() else left.unlink()
    for seconds in longer:
        whole_error(seconds)


def command(name, *longer):
    return [sys.executable, __file__, "start", name, *map(str, longer)]


def show(name):
    for f in sorted((ROOT / name / "prepared").rglob("*")):
        if f.is_file() and f.suffix in {".o", ".so", ".gch"}:
            print("  ", f.relative_to(ROOT), f.stat().st_size, flush=True)


def killed_when(name, pattern):
    """End a start as the agent does (the whole group), at once when such a file is there."""
    child = subprocess.Popen(command(name), start_new_session=True)
    prepared = ROOT / name / "prepared"
    while child.poll() is None:
        if found := [f for f in prepared.rglob(pattern) if f.is_file()]:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            print(f"KILLED {name} at {found[0].name}, {found[0].stat().st_size} bytes", flush=True)
            break
        time.sleep(0.002)
    else:
        print(f"NOT KILLED {name}", flush=True)
    show(name)
    for _ in range(2):
        subprocess.run(command(name), check=False)
    show(name)


match sys.argv[1]:
    case "start":
        start(sys.argv[2], [float(s) for s in sys.argv[3:]])
    case "like-agent":
        make_bundle()
        for _ in range(2):
            subprocess.run(command("engine-1", 1, 10, 41, 100, 0.5), check=False)
        show("engine-1")
        print("--- without the libraries, but with the rest", flush=True)
        for so in (ROOT / "engine-1/prepared").rglob("*.so"):
            so.unlink()
        subprocess.run(command("engine-1"), check=False)
        show("engine-1")
    case "emptied" | "left-alone" as how:
        make_bundle()
        os.environ["TORCH_LOGS"] = "recompiles"
        for lengths in ((0.5,), (5, 20, 41, 1, 0.3, 30.01)):
            for _ in range(2):
                subprocess.run(command(f"{how}-{len(lengths)}", *lengths), check=False)
    case "killed":
        make_bundle()
        for name in ("kernel-1", "kernel-2"):
            killed_when(name, "*.main.so")
