"""Show that the CPU agent's image can compile the main model, and that it is kept.

    compiling_in_the_image.py compiled    the first start: it is compiled
    compiling_in_the_image.py kept        the next one, in the same folder: it is found there
    compiling_in_the_image.py again       one after a start that was killed while it wrote a library

Run by tools/check_images.sh in the image. The core goes on with the model as it is when compiling
fails, and no caption is different, so nothing else would notice. The model here is of the real
one's kind, which isn't in the repository, but it is tiny and knows nothing.
"""

import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile
import torch  # type: ignore[import-not-found]  # only the image has it, and the next
from transformers import (  # type: ignore[import-not-found]
    Wav2Vec2Config,
    Wav2Vec2ForCTC,
)

from quran_engine import places
from quran_engine.audio import SAMPLE_RATE
from quran_engine.process import (
    _FINISHED,
    Settings,
    _close_prepared,
    _open_prepared,
    _set_environment,
)

SCRATCH = Path("/scratch")
BUNDLE, WORK = SCRATCH / "bundle", SCRATCH / "engine-1"
PREPARED, RECORDING = WORK / "prepared", WORK / "recording"


def main() -> None:
    """Start as an engine does, and listen to noise."""
    start = sys.argv[1]
    if start == "compiled":
        make_bundle()
    elif start == "again":
        spoil()
    before = libraries()
    shutil.rmtree(RECORDING, ignore_errors=True)
    RECORDING.mkdir(parents=True)
    _open_prepared(PREPARED)
    _set_environment(Settings(), prepared=PREPARED)
    tempfile.tempdir = str(RECORDING)
    places.use(data=BUNDLE, work=RECORDING)
    from quran_engine.core import quran_timeline as first  # noqa: PLC0415  # it reads settings then

    first.ctc_logprobs(noise(3))
    plain = first._EAGER[0]  # noqa: SLF001  # nothing else tells
    if first._CTC[0] is plain:  # noqa: SLF001
        # Once more without the core, which shows only the beginning of the error.
        torch.compile(plain, dynamic=True)(torch.zeros(1, 3 * SAMPLE_RATE))
        sys.exit("the model wasn't compiled")
    _close_prepared(PREPARED, first)
    if (libraries() == before) != (start == "kept"):
        sys.exit(f"{start}: before there was {before}, and now {libraries()}")

    # Then a recording comes, and the folder for temporary files is emptied after each.
    shutil.rmtree(RECORDING)
    RECORDING.mkdir()
    graphs = dict(torch._dynamo.utils.counters["stats"])  # noqa: SLF001  # what was compiled
    for seconds in (0.5, 1, 20, 41):
        heard = first.ctc_logprobs(noise(seconds))
        compiled, first._CTC[0] = first._CTC[0], plain  # noqa: SLF001
        if compiled is plain:
            sys.exit(f"after {seconds} s of sound the model isn't the compiled one any more")
        if not np.allclose(heard, first.ctc_logprobs(noise(seconds)), atol=1e-4):
            sys.exit(f"{seconds} s of sound are heard differently")
        first._CTC[0] = compiled  # noqa: SLF001
    if graphs != dict(torch._dynamo.utils.counters["stats"]):  # noqa: SLF001
        sys.exit("something was compiled in the middle of a job")
    print(f"the main model is {start}")


def make_bundle() -> None:
    """Make the model, and what the engine knows a bundle by."""
    torch.manual_seed(0)
    small = Wav2Vec2Config(
        vocab_size=8, hidden_size=32, num_hidden_layers=2, num_attention_heads=2,
        intermediate_size=64, conv_dim=(32,) * 7, num_conv_pos_embeddings=16,
        num_conv_pos_embedding_groups=2, do_stable_layer_norm=True, feat_extract_norm="layer",
    )  # fmt: skip
    Wav2Vec2ForCTC(small).save_pretrained(BUNDLE / "models/w2v-quran-large")
    (BUNDLE / "quran.json").write_text("{}")


def spoil() -> None:
    """Leave what a start leaves that is killed while a library is being written."""
    (PREPARED / _FINISHED).unlink()
    for library in PREPARED.rglob("*.so"):
        library.write_bytes(b"")


def libraries() -> dict[str, int]:
    """Return what is compiled, and when it was written."""
    return {str(file): file.stat().st_mtime_ns for file in PREPARED.rglob("*.so")}


def noise(seconds: float) -> str:
    """Make a recording."""
    wav = WORK / "noise.wav"
    samples = np.random.default_rng(0).normal(0, 0.01, int(seconds * SAMPLE_RATE))
    soundfile.write(wav, samples, SAMPLE_RATE)
    return str(wav)


if __name__ == "__main__":
    main()
