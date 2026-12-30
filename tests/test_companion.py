"""Choosing language and voice."""
import json

import numpy as np
import pytest

from deckotron.__main__ import change_settings, show
from deckotron.answer import MOODS
from deckotron.effects import STYLES
from deckotron.companion import LOCALES, OPTIONS, Choice, Companion, button_names, system_prompt, describe, placed


class Session:
    def __init__(self, locale):
        self.language, self.open = locale["speech_language"], True

    async def warm(self, question):
        if self.language == Session.broken:
            raise RuntimeError("no login")

    async def close(self):
        self.open = False


class Piper:
    rate, running = 1000, 0

    def __init__(self, name, speed):
        self.speed = speed
        Piper.running += 1

    def speak(self, text):
        yield (np.sin(np.arange(int(500 / self.speed))) * 9000).astype(np.int16).tobytes()

    def close(self):
        Piper.running -= 1


@pytest.fixture
async def companion(tmp_path):
    Session.broken, Piper.running = None, 0
    (tmp_path / "settings.json").write_text('{"language": "de-DE"}')          # the default is English
    c = Companion(Session, lambda pcm, language: language, Piper, tmp_path / "settings.json")
    await c.start()
    return c


def test_every_locale_has_the_same_texts():
    keys = [(set(locale), set(locale["ui"])) for locale in LOCALES.values()]
    assert set(LOCALES) == {"de-DE", "en-US"} and all(k == keys[0] for k in keys)


@pytest.mark.parametrize("name", LOCALES)
def test_the_model_knows_the_games_the_contract_and_the_language_variety(name):
    prompt = system_prompt(LOCALES[name], ["Hades", "Dave the Diver"])
    assert all(part in prompt for part in ("Hades, Dave the Diver", name, "<say>", "<show>", "<mood>", "deck_status"))


async def test_english_switches_everything_at_once(companion):
    german = companion.session
    await companion.change(Choice("en-US"))
    assert companion.session.language == "en" and not german.open
    assert companion.transcribe(b"") == "en"
    assert companion.describe()["ui"]["history"] == "History"


async def test_volume_takes_effect_without_restarting_the_voice(companion):
    voice, before = companion.voice, np.frombuffer(b"".join(companion.voice.speak("x")), np.int16)
    await companion.change(companion.choice.but("volume", "20"))
    after = np.frombuffer(b"".join(companion.voice.speak("x")), np.int16)
    assert companion.voice is voice and np.abs(after).max() < np.abs(before).max() * 0.25


async def test_the_choice_survives_a_restart(companion, tmp_path):
    await companion.change(Choice("en-US", "left"))
    assert Companion(Session, None, None, tmp_path / "settings.json").choice == Choice("en-US", "left")


@pytest.mark.parametrize("content", ["", "[]", '{"language":"xx","voice":"small"}', '{"nope":1}'])
def test_a_broken_settings_file_means_defaults(tmp_path, content):
    (tmp_path / "s.json").write_text(content)
    assert Companion(Session, None, None, tmp_path / "s.json").choice == Choice()


def test_the_command_line_changes_one_setting_and_keeps_the_others(tmp_path, capsys):
    assert change_settings(tmp_path, ["color=blue", "language=de-DE"]) == 0
    assert change_settings(tmp_path, ["position=bottom-left"]) == 0
    assert Companion(Session, None, None, tmp_path / "settings.json").choice == Choice("de-DE", "bottom-left", color="blue")
    assert change_settings(tmp_path, ["position=moon"]) == 2
    assert "bottom-left" in capsys.readouterr().err
    assert change_settings(tmp_path, []) == 0


def test_settings_of_an_older_version_still_count(tmp_path):
    (tmp_path / "s.json").write_text('{"language":"de-DE","voice":"big","color":"blue"}')         # the choice of a voice is gone, positions came later
    assert Companion(Session, None, None, tmp_path / "s.json").choice == Choice("de-DE", "top-right", color="blue")


def test_one_setting_at_a_time():
    assert Choice().but("button", "R4") == Choice(button="R4")
    assert Choice().but("button", "A") == Choice() and Choice().but("nope", "x") == Choice()


def test_describe_is_json_for_the_plugin(tmp_path, capsys):
    change_settings(tmp_path, ["language=en-US", "button=R5"])
    capsys.readouterr()
    assert show(tmp_path) == 0
    told = json.loads(capsys.readouterr().out)
    assert told["settings"]["button"] == "R5" and told["ui"]["plugin_talk"] == "Hold {button} and talk"


async def test_unknown_settings_are_ignored(companion):
    await companion.change(Choice("../../etc"))
    assert companion.choice == Choice("de-DE")


async def test_if_the_new_language_fails_the_old_one_stays(companion):
    Session.broken = "en"
    with pytest.raises(RuntimeError):
        await companion.change(Choice("en-US"))
    assert companion.choice == Choice("de-DE") and companion.session.open and Piper.running == 1


async def test_only_one_voice_runs_and_moving_the_eyes_does_not_restart_it(companion):
    voice = companion.voice
    await companion.change(Choice("de-DE", "left"))
    assert companion.voice is voice
    await companion.change(Choice("en-US", "left"))
    assert companion.voice is not voice and Piper.running == 1
    await companion.close()
    assert Piper.running == 0


def test_the_body_can_offer_every_option(tmp_path):
    options = Companion(Session, None, None).describe()["options"]
    assert [o["name"] for o in options["language"]] == ["Deutsch", "English"]
    assert "voice" not in options
    assert [o["id"] for o in options["button"]] == ["L5", "R5", "L4", "R4", "View+L5"]
    assert all(f"setting_{name}" in LOCALES[language]["ui"] for name in options for language in LOCALES)
    assert all(o["name"] != o["id"] for name in options if name != "button" for o in options[name])
    assert len(options["position"]) == 9 and all(o["name"] for o in options["position"])


@pytest.mark.parametrize("language", LOCALES)
@pytest.mark.parametrize("talk", OPTIONS["button"])
def test_the_tour_names_the_chosen_buttons_and_fits_the_bubble(language, talk):
    names = button_names(talk, LOCALES[language]["ui"])
    assert len({names["button"], names["yes"], names["no"]}) == 3
    for step in placed(LOCALES[language], "Anthropic")["tour"]:
        said = step["say"].format(**names) if "say" in step else " ".join(part["say"] for part in step["scene"])
        shown = step["show"].format(**names)
        assert all(part["mood"] in MOODS and part.get("style", "grand") in STYLES for part in step.get("scene", []))
        assert step["mood"] in MOODS and "{" not in shown + said and len(shown) <= 120
    assert names["button"] in placed(LOCALES[language], "Anthropic")["tour"][1]["show"].format(**names)


@pytest.mark.parametrize("language", LOCALES)
def test_the_texts_name_the_place_where_the_words_go(language):
    here = placed(LOCALES[language], "server.lan")
    said = json.dumps([here["ui"]["plugin_privacy"], here["ui"]["ask_look"], here["tour"]], ensure_ascii=False)
    assert said.count("server.lan") >= 4 and "Anthropic" not in said and "{place}" not in json.dumps(here)
    assert describe(Choice(language), "server.lan")["ui"]["ask_look"].count("server.lan") == 1
