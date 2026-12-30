"""Local speech recognition. Nothing leaves the machine."""
import logging
import re
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
RATE = 16000
QUIET = 0.0002                      # RMS of the loudest 5 % of frames below which the microphone gave nothing. Speech can be faint: the
                                    # Deck's microphone is turned down by 14 dB, and 0.004 here threw away what the model understands

# Recognisers describe noise in brackets, and Whisper models invent subtitle credits when they hear nothing.
_NOISE = re.compile(r"\*[^*]*\*|\[[^\]]*\]|\([^)]*\)|♪+")
_CREDITS = re.compile(r"^\W*(untertitel(ung)?\b.*|vielen dank fürs zuschauen\W*|copyright\b.*)$", re.I)


def level(audio: np.ndarray) -> float:
    frames = audio[: len(audio) // 480 * 480].reshape(-1, 480)
    return float(np.percentile(np.sqrt((frames**2).mean(axis=1)), 95)) if len(frames) else 0.0


def is_quiet(audio: np.ndarray) -> bool:
    return level(audio) < QUIET


def clean(text: str) -> str:
    text = re.sub(r"\s+", " ", _NOISE.sub(" ", text)).strip()
    return "" if _CREDITS.match(text) else text


class Ears:
    """transcribe.cpp: Vulkan on the Deck, Metal on the Mac, CPU if neither works."""

    def __init__(self, model: Path, games: list[str]) -> None:
        import transcribe_cpp
        transcribe_cpp.set_log_callback(lambda *_: None)
        self._model = transcribe_cpp.Model(model)
        self._session = self._model.session(n_threads=4)
        self._options = {}
        if self._model.supports("vocabulary"):
            self._options["vocabulary"] = games
        self._session.run(np.zeros(RATE, np.float32), language="de", **self._options)      # compiles the GPU kernels

    def transcribe(self, pcm: bytes, language: str) -> str:
        """16 kHz mono PCM16 in, text out; an empty string if nobody spoke. Blocking, not re-entrant."""
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        text = "" if is_quiet(audio) else clean(self._session.run(audio, language=language, **self._options).text)
        if not text:            # no words are ever logged, only what tells a dead microphone from a deaf model
            log.info("nothing recognised: %.1f s, level %.4f, %.0f %% of it exactly zero", len(audio) / RATE, level(audio),
                     100 * float((audio == 0).mean()) if len(audio) else 0)
        return text
