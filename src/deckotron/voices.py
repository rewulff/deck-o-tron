"""Local speech synthesis. A voice has a ``rate`` and ``speak(text) -> blocks of PCM16``."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import wave
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path

import numpy as np

from .effects import ECHO_S, EFFECTS, GRAND_GAIN, STYLES

AUDIBLE = 300           # of 32768
LEAD_S = 0.02


def without_leading_silence(blocks: Iterator[bytes], rate: int) -> Iterator[bytes]:
    """Piper starts every sentence with about 0.2 s of silence, which the listener takes for waiting."""
    held = b""
    for block in blocks:
        held += block
        loud = np.flatnonzero(np.abs(np.frombuffer(held, np.int16).astype(np.int32)) > AUDIBLE)
        if len(loud):
            yield held[2 * max(0, int(loud[0]) - int(LEAD_S * rate)):]
            yield from blocks
            return


class Piper:
    """The speech program Piper, run as a program of its own through its own command line.

    It is not part of this project (GPL-3.0); `deck-o-tron setup` puts it into the folder ``program``. It reads one sentence per
    line and writes one WAV file each, into memory where the system has a place for that. It runs with low priority, so the
    game comes first.
    """

    def __init__(self, model: Path, program: Path, speed: float = 1.0) -> None:
        config = json.loads(Path(f"{model}.json").read_text(encoding="utf-8"))
        self.rate = config["audio"]["sample_rate"]
        shared = Path("/dev/shm")
        self._folder = tempfile.TemporaryDirectory(prefix="deck-o-tron-voice-", dir=shared if shared.is_dir() else None)
        self._command = ["nice", "-n", "10", sys.executable, "-m", "piper_tts", "--model", str(model), "--output-dir", self._folder.name,
                         "--length-scale", str(config["inference"]["length_scale"] / speed)]
        self._path = os.pathsep.join([p for p in (os.environ.get("PYTHONPATH"), str(program.resolve())) if p])
        self._process: subprocess.Popen | None = None
        self._turn = threading.Lock()       # one sentence at a time, also when a cancelled one is still being made
        list(self.speak("Bereit."))

    def speak(self, text: str) -> Iterator[bytes]:
        line = " ".join(text.split())
        if line:
            with self._turn:
                pcm = self._ask(line)
            yield from without_leading_silence(iter([pcm]), self.rate)

    def close(self) -> None:
        if self._process:
            self._process.kill()
            self._process.wait()
        self._folder.cleanup()

    def _ask(self, line: str) -> bytes:
        if self._process is None or self._process.poll() is not None:
            self._process = subprocess.Popen(self._command, stdin=subprocess.PIPE, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                             text=True, encoding="utf-8", env={**os.environ, "PYTHONPATH": self._path})
        said = []
        with suppress(BrokenPipeError):
            self._process.stdin.write(line + "\n")
            self._process.stdin.flush()
        for report in self._process.stderr:
            if match := re.search(r"Wrote (.+\.wav)$", report.strip()):
                file = Path(match[1])
                with wave.open(str(file)) as audio:
                    pcm = audio.readframes(audio.getnframes())
                file.unlink()
                return pcm
            said.append(report)
        raise RuntimeError(f"Piper ended: {''.join(said)[-400:]}")


LOUDNESS, PEAK = 0.1, 0.95


def robot(x: np.ndarray, rate: int, *, pitch: float, comb_ms: float, ring_hz: float, mix: float) -> np.ndarray:
    """An honest machine instead of an almost human voice: shifted pitch, a short comb filter, some ring modulation."""
    if not len(x) or not np.abs(x).max():
        return x
    x = np.interp(np.arange(0, len(x), pitch), np.arange(len(x)), x)
    delay, y = int(rate * comb_ms / 1000), x.copy()
    for k in range(1, 5):
        if delay * k < len(x):
            y[delay * k:] += x[:-delay * k] * 0.55**k
    y = (1 - mix) * y + 1.6 * mix * y * np.sin(2 * np.pi * ring_hz * np.arange(len(y)) / rate)
    loud = y[np.abs(y) > 0.01 * np.abs(y).max()]
    if not len(loud):
        return y
    return y * min(LOUDNESS / np.sqrt(np.mean(loud**2)), PEAK / np.abs(y).max())


def louder(x: np.ndarray, gain: float) -> np.ndarray:
    """Turn the voice up or down. Peaks are rounded off instead of clipped."""
    x, knee = x * gain, 0.8
    over = np.abs(x) > knee
    x[over] = np.sign(x[over]) * (knee + (1 - knee) * np.tanh((np.abs(x[over]) - knee) / (1 - knee)))
    return x


def echoing_end(x: np.ndarray, rate: int) -> np.ndarray:
    """The last syllable comes back three times, each time fainter."""
    loud = np.flatnonzero(np.abs(x) > 0.05 * np.abs(x).max()) if len(x) and np.abs(x).max() else []
    if not len(loud):
        return x
    x, step = x[:loud[-1] + 1], int(rate * ECHO_S)
    last = x[-step:] * np.minimum(1, np.arange(min(step, len(x))) / (0.04 * rate))
    return np.concatenate([x, *(last * 0.45**k for k in range(1, 4))])


class Robot:
    """A Piper voice with one of the EFFECTS on top. ``start(speed)`` starts the voice."""

    def __init__(self, start: Callable[[float], Piper], effect: str) -> None:
        self._effect = dict(EFFECTS[effect])
        self._piper = start(self._effect.pop("speed"))
        self.rate, self.gain = self._piper.rate, 1.0

    def speak(self, text: str, style: str = "") -> Iterator[bytes]:
        for block in self._piper.speak(text):
            x = np.frombuffer(block, np.int16) / 32768
            if style:
                x, gain = echoing_end(robot(x, self.rate, **STYLES[style]), self.rate), self.gain * GRAND_GAIN
            else:
                x, gain = robot(x, self.rate, **self._effect), self.gain
            yield (louder(x, gain) * 32767).astype(np.int16).tobytes()

    def close(self) -> None:
        self._piper.close()
