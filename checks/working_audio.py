"""Make the working audio of a list of recordings, for the caption gate through `process`.

    uv run checks/working_audio.py LIST FOLDER

FOLDER gets a FLAC for each recording, and `list.txt` with their paths. Those that are there stay.
"""

import sys
from pathlib import Path

from quran_engine.audio import NotAudioError, make_working_audio

LONGEST = 2 * 3600


def main() -> None:
    """Read the command line and work."""
    recordings = [Path(line) for line in Path(sys.argv[1]).read_text().splitlines() if line]
    folder = Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for recording in recordings:
        audio = folder / f"{recording.name}.flac"
        if not audio.exists():
            try:
                make_working_audio(recording, audio, longest=LONGEST)
            except NotAudioError as error:
                print(f"{recording.name}: {error}", flush=True)
                continue
        made.append(audio)
    (folder / "list.txt").write_text("".join(f"{audio}\n" for audio in made))
    print(f"{len(made)} of {len(recordings)}")


if __name__ == "__main__":
    main()
