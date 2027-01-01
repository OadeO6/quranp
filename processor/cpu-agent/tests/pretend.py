"""An engine that only pretends, in a process like a real one's: `pretend.py [how it starts]`.

What it does with a recording is what the recording says.
"""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from quran_engine.process import (
    MEMORY_EXIT,
    CancelledError,
    Mark,
    Options,
    OutOfMemoryError,
    Part,
    Processed,
    RecordingTooLongError,
    UnusableAudioError,
)
from quran_engine.result import Recitation
from quranp_cpu_agent.inside import serve


class Pretend:
    def process(
        self,
        audio: Path,
        options: Options | None = None,
        *,
        on_progress: Callable[[Mark], None],
        cancel: Callable[[], bool],
    ) -> Processed:
        on_progress(Mark(Part.LISTENING, 0, 2))
        what = audio.read_text()
        print("a library prints something")
        print(f"it is asked to {what}", file=sys.stderr, flush=True)
        match what.split():
            case ["wait"]:
                while not cancel():
                    time.sleep(0.01)
                raise CancelledError
            case ["take", "a", "while"]:
                for done in range(10):
                    on_progress(Mark(Part.LISTENING, done / 5, 2))
                    time.sleep(0.15)
            case ["hang"]:
                hang_here()
            case ["leave", "a", "child"]:
                child = subprocess.Popen(["/bin/sleep", "300"])
                Path(audio.parent, "child").write_text(str(child.pid))
                hang_here()
            case ["die"]:
                os.kill(os.getpid(), signal.SIGKILL)
            case ["run", "out"]:
                os._exit(MEMORY_EXIT)
            case ["refuse"]:
                raise UnusableAudioError("it is no sound")
            case ["lack", "memory"]:
                raise OutOfMemoryError("no room just now")
            case ["be", "too", "long"]:
                raise RecordingTooLongError("no room ever")
            case ["fail"]:
                raise KeyError("ayah")
        on_progress(Mark(Part.PLACING_CAPTIONS, 0, 1, seconds=1.5))
        waqf = options is not None and options.waqf
        found = Recitation(float(os.getpid()), False, waqf, (), (), ())
        return Processed(found, {Part.LISTENING: 1.5})


def hang_here() -> None:
    time.sleep(300)


def load() -> Pretend:
    match sys.argv[1:]:
        case ["slowly"]:
            time.sleep(1)
        case ["never"]:
            time.sleep(300)
        case ["at", "the", "second", "try", folder]:
            if not (tried := Path(folder, "tried")).exists():
                tried.touch()
                os.kill(os.getpid(), signal.SIGKILL)
        case ["once", folder]:
            if (started := Path(folder, "started")).exists():
                sys.exit("the models are not there any more")
            started.touch()
        case ["badly"]:
            sys.exit("the models are not there")
        case ["telling", file]:
            Path(file).write_text("\n".join(os.environ))
    return Pretend()


if __name__ == "__main__":
    serve(load)
