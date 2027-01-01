"""Recordings for the tests, made up when they are needed."""

import io

import numpy as np
import soundfile


def sound(seconds: float, hertz: float) -> bytes:
    """Make a recording that no other test has."""
    time_ = np.arange(int(seconds * 44_100)) / 44_100
    file = io.BytesIO()
    soundfile.write(file, 0.3 * np.sin(2 * np.pi * hertz * time_), 44_100, format="WAV")
    return file.getvalue()
