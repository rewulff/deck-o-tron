"""When it speaks up about the battery by itself."""
import pytest

from deckotron.companion import LOCALES, OPTIONS, Choice
from deckotron.low_battery import LowBattery, texts


def on(percent, state="Discharging", **more):
    return {"percent": percent, "state": state, **more}


def test_it_is_off_by_default_and_then_silent():
    assert Choice().battery == "off" and not LowBattery().due(on(1), "off")


@pytest.mark.parametrize("battery", [{}, {"percent": 5}, on(None), on(21), on(5, "Charging"), on(5, "Not charging")])
def test_no_reason_to_speak(battery):
    assert not LowBattery().due(battery, "20")


def test_once_per_discharge_and_again_after_charging():
    watch = LowBattery()
    assert watch.due(on(20), "20") and watch.due(on(19), "20")      # not told yet: it was busy
    watch.told("20")
    assert not watch.due(on(18), "20") and not watch.due(on(18), "30")
    assert not watch.due(on(18), "10") and watch.due(on(10), "10")  # a lower limit is a new wish
    watch.due(on(30, "Charging"), "20")
    assert watch.due(on(15), "20")


@pytest.mark.parametrize("language", LOCALES)
def test_every_line_names_the_percent_and_nothing_stays_open(language):
    locale = LOCALES[language]
    for line in locale["low_battery"]:
        for battery in (on(15, remaining="40 min"), on(15)):
            said, shown = texts(locale, battery, lambda _, line=line: line)
            assert "15" in said and "15" in shown and "{" not in said + shown and ("40 min" in shown) == ("remaining" in battery)


def test_the_menu_shows_percent():
    from deckotron.companion import describe
    names = [o["name"] for o in describe(Choice("de-DE"))["options"]["battery"]]
    assert names[0] == "Aus" and names[1:] == [f"{p} %" for p in OPTIONS["battery"][1:]]
