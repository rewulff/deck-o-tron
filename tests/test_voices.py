import json
import os
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from deckotron import voices

RATE = 1000


def pcm(*values):
    return np.array(values, np.int16).tobytes()


def test_leading_silence_is_cut_across_blocks_and_the_rest_is_untouched():
    blocks = [pcm(*[0] * 300), pcm(*[5] * 200, 9000, 0, 0), pcm(0, 0, 7)]
    out = np.frombuffer(b"".join(voices.without_leading_silence(iter(blocks), RATE)), np.int16)
    assert out[20] == 9000 and list(out[-5:]) == [0, 0, 0, 0, 7] and len(out) == 26


def test_immediate_speech_loses_nothing():
    assert b"".join(voices.without_leading_silence(iter([pcm(9000, 1)]), RATE)) == pcm(9000, 1)


def test_pure_silence_yields_nothing():
    assert list(voices.without_leading_silence(iter([pcm(0, 0)]), RATE)) == []


@pytest.mark.parametrize("effect", voices.EFFECTS)
def test_the_effect_is_audible_never_clips_and_survives_odd_input(effect):
    settings = {k: v for k, v in voices.EFFECTS[effect].items() if k != "speed"}
    tone = np.sin(np.arange(22050) * 0.05) * 0.9
    out = voices.robot(tone, 22050, **settings)
    assert np.abs(out).max() <= 0.96 and np.sqrt(np.mean(out**2)) > 0.05
    for odd in (np.zeros(500), np.zeros(0), tone[:3]):
        assert np.isfinite(voices.robot(odd, 22050, **settings)).all()


def test_volume_changes_loudness_without_clipping():
    tone = np.sin(np.arange(22050) * 0.05) * 0.5
    loud = lambda gain: np.sqrt(np.mean(voices.louder(tone.copy(), gain) ** 2))
    assert loud(0.2) < loud(1.0) * 0.25 and loud(1.0) == pytest.approx(np.sqrt(np.mean(tone**2)))
    assert loud(2.0) > loud(1.0) * 1.5 and np.abs(voices.louder(tone * 1.9, 2.0)).max() <= 1.0


def test_small_is_higher_than_big():
    tone = np.sin(2 * np.pi * 200 * np.arange(22050) / 22050)
    peak = {name: np.argmax(np.abs(np.fft.rfft(voices.robot(tone, 22050, **{k: v for k, v in e.items() if k != "speed"}), 22050)))
            for name, e in voices.EFFECTS.items()}
    assert peak["small"] > 200 > peak["big"]


@pytest.fixture
def piper(tmp_path):
    (tmp_path / "voice.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 1000}, "inference": {"length_scale": 1.0}}))
    voice = voices.Piper(tmp_path / "voice.onnx", Path(__file__).with_name("fake_piper"), speed=1.25)
    yield voice
    voice.close()


def said(voice, text):
    """Length of the text, length scale in thousandths and process, as the stand-in for Piper encodes them."""
    return np.frombuffer(b"".join(voice.speak(text)), np.int16)[1:].tolist()


def test_piper_runs_beside_us_and_answers_sentence_by_sentence(piper):
    first, second = said(piper, "Eins."), said(piper, "Größer als eins.")
    assert first[:2] == [5, 800] and second[:2] == [16, 800]
    assert first[2] == second[2] != os.getpid() % 30000


def test_line_breaks_stay_one_sentence_and_nothing_is_said_for_nothing(piper):
    assert said(piper, "Eins\nzwei")[0] == 9 and said(piper, " \n") == []


def test_a_dead_piper_is_an_error_once_and_comes_back(piper):
    with pytest.raises(RuntimeError, match="Piper ended"):
        said(piper, "die")
    assert said(piper, "Da.")[0] == 3


def test_a_cancelled_sentence_never_ends_up_in_the_next_one(piper):
    results = {}
    threads = [threading.Thread(target=lambda n=n: results.update({n: said(piper, "x" * n)[0]})) for n in range(1, 12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == {n: n for n in range(1, 12)}


def test_closing_ends_the_program_and_removes_its_files(piper):
    process, folder = piper._process, Path(piper._folder.name)
    piper.close()
    assert process.poll() is not None and not folder.exists()


def test_our_code_never_imports_piper():
    source = Path(voices.__file__).parent
    assert subprocess.run(["grep", "-rnE", r"^\s*(import|from) piper", str(source), "--include=*.py"], capture_output=True).stdout == b""


def test_the_big_entrance_ends_with_an_echo_that_fades():
    rate = 1000
    x = np.concatenate([np.full(600, 0.5), np.zeros(300)])          # a word and silence
    y = voices.echoing_end(x, rate)
    parts = [np.abs(y[600 + 340 * k:600 + 340 * (k + 1)]).max() for k in range(3)]
    assert (y[:600] == x[:600]).all() and 0.5 > parts[0] > parts[1] > parts[2] > 0
    assert len(voices.echoing_end(np.zeros(10), rate)) == 10 and len(voices.echoing_end(np.zeros(0), rate)) == 0
