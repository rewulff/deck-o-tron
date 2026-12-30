import numpy as np
import pytest

from deckotron.ears import clean, is_quiet


def test_only_a_microphone_that_gives_nothing_is_quiet_faint_speech_is_not():
    noise = np.random.default_rng(1).normal(0, 1, 32000).astype(np.float32)
    assert is_quiet(np.zeros(32000, np.float32)) and is_quiet(noise * 0.0001) and is_quiet(noise[:10])
    assert not is_quiet(noise * 0.03) and not is_quiet(noise * 0.001)


def test_one_short_word_in_a_long_press_is_not_quiet():
    audio = np.zeros(48000, np.float32)
    audio[20000:25000] = 0.05
    assert not is_quiet(audio)


@pytest.mark.parametrize("raw,want", [("*German*", ""), ("[Musik]", ""), (" Hallo  du. ", "Hallo du."),
                                      ("Untertitelung des ZDF, 2020", ""), ("Vielen Dank fürs Zuschauen!", ""),
                                      ("Gibt es Untertitel in Hades?", "Gibt es Untertitel in Hades?")])
def test_recogniser_noise_is_removed(raw, want):
    assert clean(raw) == want
