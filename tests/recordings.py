"""Recordings for the tests, made up when they are needed."""

import io
from pathlib import Path

import numpy as np
import soundfile


def sound(seconds: float, hertz: float) -> bytes:
    """Make a recording that no other test has."""
    time_ = np.arange(int(seconds * 44_100)) / 44_100
    file = io.BytesIO()
    soundfile.write(file, 0.3 * np.sin(2 * np.pi * hertz * time_), 44_100, format="WAV")
    return file.getvalue()


def heard_in(file: Path) -> str:
    """Say what a recording made here sounds like, also after it was converted."""
    samples, rate = soundfile.read(file, always_2d=True)
    loudness = np.abs(np.fft.rfft(samples[:, 0]))
    return heard(float(np.argmax(loudness)) * rate / len(samples))


def heard(hertz: float) -> str:
    """Say it of a tone. To 10 Hz, because converting may move it a little."""
    return f"heard {round(hertz, -1):.0f} Hz"
