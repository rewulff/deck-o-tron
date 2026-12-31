"""The live monitor: the picture fits the terminal, survives missing values, and names who computes."""

import importlib.util
import re
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("deck_top", Path(__file__).parent.parent / "scripts" / "deck-top.py")
top = importlib.util.module_from_spec(spec)
spec.loader.exec_module(top)

SAMPLE = {"cpu": 12, "cores": [3, 97], "gpu": 99, "ram": 8000, "ram_total": 14797, "swap": 1000, "gpu_memory": 3000, "clock": 1600, "temperature": 70,
          "watts": 14.2, "battery": 80, "charging": "Discharging",
          "processes": [[1, "main", "/x/llm/main --backend=gpu --model_path=e4b.litertlm", 20, 98, 3000]]}
HISTORY = {"cpu": [10, 12], "gpu": [0, 99], "ram": [50, 54]}


def plain(text: str) -> list[str]:
    return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", text).split("\n")


@pytest.mark.parametrize(("width", "lines"), [(80, 24), (200, 60), (60, 16)])
def test_the_picture_fits_the_terminal(width, lines):
    shown = plain(top.screen(SAMPLE, HISTORY, width, lines))
    assert len(shown) < lines and max(map(len, shown)) <= width


def test_a_full_value_fills_the_column_and_zero_leaves_it_empty():
    assert top.graph([0, 100], 2, 3) == [" █"] * 3


def test_the_newest_value_is_on_the_right_and_old_ones_fall_out():
    assert top.graph([100, 0, 100], 2, 1) == [" █"] and top.graph([100], 3, 1) == ["  █"]


def test_it_names_the_program_behind_a_plain_name():
    text = "\n".join(plain(top.screen(SAMPLE, HISTORY, 100, 30)))
    assert "main --backend=gpu" in text and "98" in text


def test_values_the_deck_does_not_give_are_shown_as_missing_not_as_zero():
    bare = SAMPLE | {"gpu": None, "watts": None}
    assert top.missing(bare) == ["gpu", "watts"] and "GPU -" in "\n".join(plain(top.screen(bare, HISTORY, 100, 30)))
