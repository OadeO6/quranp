"""Show that the CPU agent's image can compile the main model, and that it is kept.

    compiling_in_the_image.py compiled    the first start: it is compiled
    compiling_in_the_image.py kept        the next one, in the same folder: it is found there

Run by tools/check_images.sh in the image. The core goes on with the model as it is when compiling
fails, and says so only among its messages, so nothing else would notice. The model here is of the
real one's kind, which isn't in the repository, but it is tiny and knows nothing.
"""

import sys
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
from quran_engine.process import Settings, _set_environment

SCRATCH = Path("/scratch")


def main() -> None:
    """Listen to noise, as an engine does when it starts."""
    bundle, work = SCRATCH / "bundle", SCRATCH / "engine-1"
    wav = work / "noise.wav"
    if sys.argv[1] == "compiled":
        work.mkdir()
        torch.manual_seed(0)
        small = Wav2Vec2Config(
            vocab_size=8, hidden_size=32, num_hidden_layers=2, num_attention_heads=2,
            intermediate_size=64, conv_dim=(32,) * 7, num_conv_pos_embeddings=16,
            num_conv_pos_embedding_groups=2, do_stable_layer_norm=True, feat_extract_norm="layer",
        )  # fmt: skip
        Wav2Vec2ForCTC(small).save_pretrained(bundle / "models/w2v-quran-large")
        (bundle / "quran.json").write_text("{}")
        noise = np.random.default_rng(0).normal(0, 0.01, 3 * SAMPLE_RATE)
        soundfile.write(wav, noise, SAMPLE_RATE)
    _set_environment(Settings(), prepared=work / "prepared")
    places.use(data=bundle, work=work)
    from quran_engine.core import quran_timeline  # noqa: PLC0415  # it reads its settings then

    quran_timeline.ctc_logprobs(str(wav))
    plain = quran_timeline._EAGER[0]  # noqa: SLF001  # nothing else tells
    if quran_timeline._CTC[0] is plain:  # noqa: SLF001
        # Once more without the core, which shows only the beginning of the error.
        torch.compile(plain, dynamic=True)(torch.zeros(1, 3 * SAMPLE_RATE))
        sys.exit("the model wasn't compiled")
    found = torch._dynamo.utils.counters["aot_autograd"]["autograd_cache_hit"]  # noqa: SLF001
    if bool(found) != (sys.argv[1] == "kept"):
        sys.exit(f"found {found} compiled before, at the start that should be {sys.argv[1]!r}")
    print(f"the main model is {sys.argv[1]}")


if __name__ == "__main__":
    main()
