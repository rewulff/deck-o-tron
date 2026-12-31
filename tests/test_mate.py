"""The rules for changing the Deck: nothing without a Yes, nothing out of bounds, and the truth afterwards."""
import asyncio
import json
import os
import re
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from deckotron import mate as m
from deckotron.companion import LOCALES, Choice, placed, wished

UI = placed(LOCALES["de-DE"], "Anthropic")["ui"]


class User:
    def __init__(self, *answers):
        self.answers, self.asked, self.meanwhile = list(answers), [], None

    async def confirm(self, text):
        self.asked.append(text)
        if self.meanwhile:
            self.meanwhile()
        return self.answers.pop(0)


LIBRARY = {1435790: "Escape Simulator", 2879840: "Escape Simulator 2", 2345678912: "Moonlighter", 1462040: "FINAL FANTASY VII REMAKE INTERGRADE",
           7: "Gauntlet™ ", 1145360: "Hades"}


def rig(*answers, **state):
    user, hands = User(*answers), m.PretendHands()
    hands.state |= state
    return m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY), user, hands


async def test_a_confirmed_change_happens_only_for_the_game_and_can_be_undone():
    mate, user, hands = rig(True, True)
    before = dict(hands.state)
    result = await mate.answer({"do": "change_performance", "frame_rate": 40})
    assert result["done"] and result["now"]["frame_rate"] == 40 and "only to Hades" in result["note"]
    assert hands.state["profile"] is True and "40" in user.asked[0] and "Hades" in user.asked[0]
    assert (await mate.answer({"do": "undo"}))["done"] and hands.state == before
    assert "nothing to undo" in (await mate.answer({"do": "undo"}))["reason"]


async def test_no_means_no():
    mate, _, hands = rig(False)
    before = dict(hands.state)
    result = await mate.answer({"do": "change_performance", "frame_rate": 40, "tdp_watts": 8})
    assert not result["done"] and "did not confirm" in result["reason"] and hands.state == before
    assert "nothing to undo" in (await mate.answer({"do": "undo"}))["reason"]


@pytest.mark.parametrize("wish", [{"frame_rate": 5}, {"frame_rate": 500}, {"frame_rate": "40"}, {"frame_rate": True}, {"tdp_watts": 3},
                                  {"tdp_watts": 40}, {"tdp_watts": 7.5}, {}, {"brightness": 3}, {"frame_rate": 40, "game": "x"}])
async def test_nonsense_never_reaches_the_user(wish):
    mate, user, hands = rig(True)
    before = dict(hands.state)
    assert (await mate.answer({"do": "change_performance", **wish}))["done"] is False
    assert user.asked == [] and hands.state == before


async def test_without_a_game_nothing_is_changed():
    mate, user, _ = rig(True, game=None)
    assert "no game" in (await mate.answer({"do": "change_performance", "frame_rate": 40}))["reason"] and user.asked == []


async def test_a_game_that_was_left_while_thinking_is_not_touched():
    mate, user, hands = rig(True)
    user.meanwhile = lambda: hands.state.update(game="Celeste")
    assert "no longer running" in (await mate.answer({"do": "change_performance", "frame_rate": 40}))["reason"]
    assert hands.state["frame_rate"] == 60


async def test_undo_waits_for_its_own_game():
    mate, _, hands = rig(True, True)
    await mate.answer({"do": "change_performance", "tdp_watts": 8})
    hands.state["game"] = "Celeste"
    assert "for Hades" in (await mate.answer({"do": "undo"}))["reason"]
    hands.state["game"] = "Hades"
    assert (await mate.answer({"do": "undo"}))["done"] and hands.state["tdp_on"] is False


async def test_what_steam_did_not_accept_is_not_reported_as_done():
    mate, _, hands = rig(True)

    async def stubborn(action, **values):
        return dict(hands.state)
    hands.do = stubborn
    result = await mate.answer({"do": "change_performance", "frame_rate": 40})
    assert not result["done"] and result["now"]["frame_rate"] == 60


@pytest.mark.parametrize("said,expected", [("Escape Simulator 2", "2879840"), ("escape simulator", "1435790"), ("Gauntlet", "7"),
                                           ("Final Fantasy VII Remake Intergrade", "1462040"), ("Moonlighter", "10074614213990416384")])
async def test_exactly_the_named_game_starts(said, expected, monkeypatch):
    monkeypatch.setattr(m, "START_WAIT_S", 0)
    mate, user, hands = rig(True, game=None)
    assert (await mate.answer({"do": "start_game", "name": said}))["done"] and hands.started == expected and len(user.asked) == 1


@pytest.mark.parametrize("said", ["Escape Simulator 3", "Fantasy", "", "../../bin/sh", None])
async def test_a_similar_title_is_offered_but_never_started(said):
    mate, user, hands = rig(True)
    result = await mate.answer({"do": "start_game", "name": said})
    assert result["done"] is False and user.asked == [] and hands.started is None
    assert said != "Escape Simulator 3" or "Escape Simulator 2" in result["reason"]


async def test_starting_needs_a_yes_and_names_the_game_that_keeps_running():
    mate, user, hands = rig(False)
    assert (await mate.answer({"do": "start_game", "name": "Escape Simulator 2"}))["done"] is False
    assert hands.started is None and "Escape Simulator 2" in user.asked[0] and "Hades" in user.asked[0]


async def test_a_running_game_is_not_started_again():
    mate, user, hands = rig()
    assert "already" in (await mate.answer({"do": "start_game", "name": "hades"}))["note"] and hands.started is None and user.asked == []


async def test_closing_a_game_needs_a_yes_and_warns_about_unsaved_progress():
    mate, user, hands = rig(False, True)
    assert (await mate.answer({"do": "stop_game"}))["done"] is False and hands.state["game"] == "Hades"
    assert "Hades" in user.asked[0] and "gespeichert" in user.asked[0]
    assert (await mate.answer({"do": "stop_game"}))["done"] is True and hands.state["game"] is None
    assert "no game" in (await mate.answer({"do": "stop_game"}))["reason"] and len(user.asked) == 2


async def test_a_game_that_does_not_close_is_not_reported_as_closed(monkeypatch):
    monkeypatch.setattr(m, "STOP_WAIT_S", 1)
    mate, user, hands = rig(True, False)
    told = []

    async def stubborn(action, **values):
        told.append(values.get("force", False))
        return dict(hands.state)
    hands.do = stubborn
    result = await mate.answer({"do": "stop_game"})
    assert result["done"] is False and "still running" in result["reason"] and not any(told) and len(user.asked) == 2


async def test_by_force_only_after_a_second_yes(monkeypatch):
    monkeypatch.setattr(m, "STOP_WAIT_S", 1)
    mate, user, hands = rig(True, True)
    do = hands.do

    async def hanging(action, **values):
        return dict(hands.state) if action == "stop" and not values.get("force") else await do(action, **values)
    hands.do = hanging
    result = await mate.answer({"do": "stop_game"})
    assert result["done"] is True and "force" in result["now"] and user.asked[0] != user.asked[1]


async def test_the_way_is_shown_in_the_users_language_and_opened_only_after_a_yes():
    for language, way in (("de-DE", "Einstellungen > Anzeige > Nachtmodus planen"), ("en-US", "Settings > Display > Schedule Night Mode")):
        user, hands = User(False, True), m.PretendHands()
        mate = m.Mate(user.confirm, lambda: LOCALES[language]["ui"], hands, language=lambda: language)
        no = await mate.answer({"do": "show_place", "topic": "night_mode_schedule"})
        assert way in user.asked[0] and no["where"] == way and no["opened"] is False and hands.opened is None
        yes = await mate.answer({"do": "show_place", "topic": "night_mode_schedule"})
        assert yes["opened"] is True and hands.opened == "/settings/display"


async def test_a_place_of_a_game_needs_the_game_and_opens_its_page():
    mate, user, hands = rig(True)
    assert "which one" in (await mate.answer({"do": "show_place", "topic": "game_check_files"}))["reason"]
    assert (await mate.answer({"do": "show_place", "topic": "game_check_files", "game": "Escape Simulator 3"}))["done"] is False
    assert "no files" in (await mate.answer({"do": "show_place", "topic": "game_check_files", "game": "Moonlighter"}))["reason"]
    assert user.asked == [] and hands.opened is None
    assert (await mate.answer({"do": "show_place", "topic": "game_check_files", "game": "hades"}))["opened"]
    assert "Hades > " in user.asked[0] and hands.opened == "/app/1145360/properties/localfiles"


async def test_a_shortcut_or_a_missing_plugin_gives_the_way_without_a_question():
    mate, user, _ = rig()
    assert "+ X" in (await mate.answer({"do": "show_place", "topic": "on_screen_keyboard"}))["where"]
    mate.hands = m.NoHands()
    assert "Bluetooth" in (await mate.answer({"do": "show_place", "topic": "bluetooth_devices"}))["where"] and user.asked == []


@pytest.mark.parametrize("topic", ["factory_reset", "", None, "/settings/system"])
async def test_what_the_guide_does_not_know_is_not_guessed(topic):
    mate, user, hands = rig(True)
    result = await mate.answer({"do": "show_place", "topic": topic})
    assert result["done"] is False and "not sure" in result["reason"] and user.asked == [] and hands.opened is None


def test_the_guide_is_complete_and_opens_only_what_the_plugin_allows():
    source = (Path(__file__).parent.parent / "plugin/src/hands.ts").read_text()
    pages = re.search(r"if \(!/(.+)/\.test\(page\)", source)[1].replace("\\/", "/")
    for topic, entry in m.GUIDE.items():
        assert all(entry[language] and all(entry[language]) for language in LOCALES), topic
        page = entry.get("open")
        assert page is None or f'"{page}"' in source or re.fullmatch(pages, page.format(appid=620)), topic


async def test_nothing_to_do_asks_nothing():
    mate, user, _ = rig(True)
    assert (await mate.answer({"do": "change_performance", "frame_rate": 60, "tdp_watts": "off"}))["done"] and user.asked == []


@pytest.mark.parametrize("language", LOCALES)
@pytest.mark.parametrize("wish", [{"frame_rate": 40}, {"frame_rate": "unlimited"}, {"tdp_watts": 8}, {"frame_rate": 30, "tdp_watts": 6}])
def test_the_question_is_ours_and_complete(language, wish):
    state = m.PretendHands().state
    text = m.question(state, m.target(state, **wish), LOCALES[language]["ui"], "Hades")
    assert text.count("?") == 1 and "Hades" in text and "{" not in text
    assert all(str(v) in text for v in wish.values() if isinstance(v, int))


@pytest.fixture
async def hub(monkeypatch):
    """The socket with a user who says yes. Short path: unix sockets allow only about 100 characters."""
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="dot-") as folder:
        user = User(*[True] * 9)
        mate, path = m.Mate(user.confirm, lambda: UI), Path(folder) / "hub"
        monkeypatch.setenv("DECKOTRON_HUB", str(path))
        async with m.Hub(path, mate):
            yield path, mate


async def ask(**request):
    return await asyncio.to_thread(m.ask_hub, request, 5)


async def plugin(path, state, lines=None):
    """What the Decky plugin does at its end."""
    reader, writer = await asyncio.open_unix_connection(path)
    writer.write(b'{"role": "hands"}\n')
    while line := await reader.readline():
        work = json.loads(line)
        if work["do"] == "apply":
            state |= {k: v for k, v in work.items() if k not in ("id", "do")}
        writer.write(json.dumps({"id": work["id"], **({"error": state["broken"]} if state.get("broken") else {"result": state})}).encode() + b"\n")


async def test_tool_brain_and_plugin_over_the_socket(hub):
    path, mate = hub
    assert "plugin" in (await ask(do="performance"))["reason"]
    state = m.PretendHands().state
    task = asyncio.create_task(plugin(path, state))
    while isinstance(mate.hands, m.NoHands):
        await asyncio.sleep(0.01)
    assert (await ask(do="performance"))["frame_rate"] == 60
    assert (await ask(do="change_performance", frame_rate=40))["now"]["frame_rate"] == 40 and state["frame_rate"] == 40
    state["broken"] = "unknown action start"            # a plugin from before there was starting
    assert "too old" in (await ask(do="performance"))["reason"]
    state["broken"] = "boom"
    assert "boom" in (await ask(do="performance"))["reason"]
    task.cancel()
    await asyncio.wait([task])


async def test_when_the_plugin_leaves_nothing_hangs(hub):
    path, mate = hub
    reader, writer = await asyncio.open_unix_connection(path)
    writer.write(b'{"role": "hands"}\n')
    while isinstance(mate.hands, m.NoHands):
        await asyncio.sleep(0.01)
    waiting = asyncio.create_task(ask(do="performance"))
    await reader.readline()
    writer.close()
    assert "did not answer" in (await waiting)["reason"]
    assert "not connected" in (await ask(do="performance"))["reason"]


async def test_garbage_and_strangers(hub):
    path, _ = hub
    assert os.stat(path).st_mode & 0o077 == 0
    for raw in (b"garbage\n", b"[]\n", b"\n"):
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(raw)
        assert await reader.readline() == b""
        writer.close()
    assert (await ask(do="rm -rf"))["done"] is False


def test_without_a_brain_the_tool_says_so(monkeypatch):
    monkeypatch.delenv("DECKOTRON_HUB", raising=False)
    assert m.ask_hub({"do": "undo"})["done"] is False
    monkeypatch.setenv("DECKOTRON_HUB", "/tmp/nobody-is-here")
    assert m.ask_hub({"do": "undo"})["done"] is False


async def test_a_tour_needs_eyes_but_no_yes(monkeypatch):
    monkeypatch.setattr(m, "EYES_WAIT_S", 0.3)
    user = User()
    for there in (True, False):
        mate = m.Mate(user.confirm, lambda: UI, m.PretendHands(), tour=lambda there=there: there)
        assert (await mate.answer({"do": "start_tour"}))["done"] is there
    assert user.asked == []


class Screen:
    def __init__(self, *games):
        self.games, self.taken = list(games), 0

    def game(self):
        return self.games.pop(0) if len(self.games) > 1 else self.games[0]

    async def take(self):
        self.taken += 1
        return b"picture", "image/jpeg"


def looker(screen, *answers, setting="ask"):
    user, signs = User(*answers), []

    async def looking():
        signs.append(screen.taken)
    return m.Mate(user.confirm, lambda: UI, m.PretendHands(), screen=screen, may_look=lambda: setting, looking=looking), user, signs


async def test_a_look_needs_a_yes_names_the_receiver_and_is_shown_before_the_picture():
    mate, user, signs = looker(Screen("Hades"), False, True)
    no = await mate.answer({"do": "look"})
    assert no["done"] is False and "image" not in no and mate._screen.taken == 0 and signs == []
    assert "Hades" in user.asked[0] and "Anthropic" in user.asked[0]
    yes = await mate.answer({"do": "look"})
    assert yes["game"] == "Hades" and yes["image"] == "cGljdHVyZQ==" and signs == [0]


async def test_the_setting_decides_about_asking_and_looking_at_all():
    screen = Screen("Hades")
    mate, user, signs = looker(screen, setting="yes")
    assert (await mate.answer({"do": "look"}))["done"] and user.asked == [] and signs == [0]
    mate, user, signs = looker(screen, True, setting="no")
    assert "switched looking off" in (await mate.answer({"do": "look"}))["reason"] and user.asked == [] and screen.taken == 1


@pytest.mark.parametrize("games", [[None], ["Hades", None], ["Hades", "Balatro"]])
async def test_steams_pages_and_another_game_are_never_looked_at(games):
    screen = Screen(*games)
    mate, _, signs = looker(screen, True)
    assert (await mate.answer({"do": "look"}))["done"] is False and screen.taken == 0 and signs == []


async def test_away_from_a_deck_there_is_nothing_to_look_at():
    assert "no game" in (await rig(True)[0].answer({"do": "look"}))["reason"]


ADDON = "~/addon %command%"


def bench(tmp_path, *answers, runs=None, options=ADDON):
    """A game with an add-on. ``runs``: how long it runs once it is started without."""
    user, hands, ran = User(*answers), m.PretendHands(), []
    hands.options = {1145360: options}
    seen = []
    act = hands.do

    async def do(action, **values):
        if action == "start":
            seen.append(hands.options[1145360])
            now = time.time()
            if runs is not None:
                ran.append((now - runs, now if runs < m.TRY_GOOD_S else None))
        return await act(action, **values)
    hands.do = do
    mate = m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, sessions=lambda appid: list(ran), notes=tmp_path / "notes.json")
    return mate, user, hands, seen


@pytest.mark.parametrize("runs,word", [(20, "was the reason"), (4, "not the only reason")])
async def test_a_try_without_the_addon_says_whether_it_runs_and_puts_it_back(tmp_path, runs, word):
    mate, user, hands, seen = bench(tmp_path, True, runs=runs)
    result = await mate.answer({"do": "launch_options", "name": "Hades", "action": "try_without"})
    assert word in result["result"] and ADDON in user.asked[0] and "Hades" in user.asked[0]
    assert seen == [""] and hands.options[1145360] == ADDON and json.loads((tmp_path / "notes.json").read_text()) == {}


async def test_no_means_the_launch_options_are_not_touched(tmp_path):
    mate, user, hands, seen = bench(tmp_path, False, False)
    for action in ("try_without", "remove"):
        assert (await mate.answer({"do": "launch_options", "name": "Hades", "action": action}))["done"] is False
    assert len(user.asked) == 2 and seen == [] and hands.options[1145360] == ADDON


async def test_they_come_back_even_if_the_start_fails_or_the_program_was_ended(tmp_path):
    mate, _, hands, _ = bench(tmp_path, True)

    async def broken(appid):
        raise RuntimeError("x")
    mate._watched_start = broken
    assert (await mate.answer({"do": "launch_options", "name": "Hades", "action": "try_without"}))["done"] is False
    assert hands.options[1145360] == ADDON
    (tmp_path / "notes.json").write_text(json.dumps({"1145360": {"title": "Hades", "options": ADDON, "why": "try"}}))      # killed in the middle
    hands.options[1145360] = ""
    await mate.give_back()
    assert hands.options[1145360] == ADDON and json.loads((tmp_path / "notes.json").read_text()) == {}


async def test_removed_for_good_can_be_undone_even_after_a_restart(tmp_path):
    mate, _, hands, _ = bench(tmp_path, True)
    assert (await mate.answer({"do": "launch_options", "name": "Hades", "action": "remove"}))["removed"] == ADDON
    assert hands.options[1145360] == ""
    await mate.give_back()                                      # that is only for interrupted tries
    assert hands.options[1145360] == ""
    user = User(True)
    again = m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, notes=tmp_path / "notes.json")
    assert (await again.answer({"do": "undo"}))["done"] and hands.options[1145360] == ADDON and ADDON in user.asked[0]
    assert "nothing to undo" in (await again.answer({"do": "undo"}))["reason"]


async def test_removed_options_can_be_put_back_by_name_even_after_a_restart_and_another_change(tmp_path):
    mate, _, hands, _ = bench(tmp_path, True)
    await mate.answer({"do": "launch_options", "name": "Hades", "action": "remove"})
    user = User(True, False, True)
    again = m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, notes=tmp_path / "notes.json")
    await again.answer({"do": "change_performance", "frame_rate": 40})

    async def back(name="Hades"):
        return await again.answer({"do": "launch_options", "name": name, "action": "put_back"})
    assert (await back())["done"] is False and hands.options[1145360] == ""       # the user said no
    assert (await back())["done"] and hands.options[1145360] == ADDON and ADDON in user.asked[-1]
    hands.options[2879840] = ""
    assert "already" in (await back())["reason"] and "nothing to put back" in (await back("Escape Simulator 2"))["reason"] and len(user.asked) == 3


async def test_putting_back_never_replaces_what_the_user_has_set_since(tmp_path):
    mate, user, hands, _ = bench(tmp_path, True, True)
    await mate.answer({"do": "launch_options", "name": "Hades", "action": "remove"})
    hands.options[1145360] = "mangohud %command%"
    assert "mangohud" in (await mate.answer({"do": "launch_options", "name": "Hades", "action": "put_back"}))["reason"]
    assert hands.options[1145360] == "mangohud %command%" and len(user.asked) == 1


@pytest.mark.parametrize("name,options", [("Moonlighter", ADDON), ("Hades", ""), ("Nope", ADDON)])
async def test_nothing_to_leave_out_asks_nothing(tmp_path, name, options):
    mate, user, _, _ = bench(tmp_path, True, options=options)
    assert (await mate.answer({"do": "launch_options", "name": name, "action": "try_without"}))["done"] is False and user.asked == []


async def test_the_tour_waits_for_eyes_that_are_still_waking_up():
    asked = []

    def eyes():
        asked.append(1)
        return len(asked) > 2
    mate = m.Mate(User().confirm, lambda: UI, m.PretendHands(), lambda: LIBRARY, tour=eyes)
    assert (await mate.answer({"do": "start_tour"}))["done"] is True and len(asked) == 3


async def test_a_decky_plugin_is_found_by_name_and_opened_only_after_a_yes():
    mate, user, hands = rig(False, True)
    assert "PowerTools" in (await mate.answer({"do": "decky_plugin"}))["installed"] and not user.asked
    assert (await mate.answer({"do": "decky_plugin", "name": "powertools"}))["opened"] is False and hands.opened is None
    assert (await mate.answer({"do": "decky_plugin", "name": "powertools"}))["opened"] is True and hands.opened == "PowerTools" and "PowerTools" in user.asked[1]


async def test_a_decky_plugin_that_is_not_there_is_not_asked_about():
    mate, user, _ = rig()
    result = await mate.answer({"do": "decky_plugin", "name": "CSS Loader"})
    assert result["done"] is False and "PowerTools" in result["reason"] and not user.asked


@pytest.mark.parametrize("wishes,after", [({"color": "blue"}, {"color": "blue"}), ({"volume": "louder"}, {"volume": "140"}), ({"volume": "quieter", "position": "left"}, {"volume": "60", "position": "left"}),
                                          ({"battery": 20}, {"battery": "20"})])
def test_what_it_may_change_about_itself(wishes, after):
    assert asdict(wished(Choice(), wishes)) == asdict(Choice()) | after


@pytest.mark.parametrize("wishes", [{}, {"look": "yes"}, {"language": "de-DE"}, {"button": "R5"}, {"color": "plaid"}, {"color": "blue", "look": "yes"}])
def test_what_it_may_not_change_about_itself(wishes):
    with pytest.raises(ValueError):
        wished(Choice(), wishes)


def test_louder_ends_somewhere():
    with pytest.raises(ValueError):
        wished(Choice(volume="200"), {"volume": "louder"})


async def test_a_game_that_hangs_before_its_first_picture_can_be_closed():
    there, told = {2879840: "Escape Simulator 2"}, []
    user, hands = User(True), m.PretendHands()
    hands.state["game"] = None          # that is what Steam says then
    do = hands.do

    async def stop(action, **values):
        if action == "stop":
            told.append(values)
            there.clear()
        return await do(action, **values)
    hands.do = stop
    mate = m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, running=lambda: dict(there))
    result = await mate.answer({"do": "stop_game"})
    assert result["done"] and told[0]["game_id"] == "2879840" and "Escape Simulator 2" in user.asked[0]
    assert "no game is running" in (await mate.answer({"do": "stop_game"}))["reason"]


async def test_the_steps_of_a_remedy_are_ours_and_stay_long():
    user, hands, shown = User(True, False), m.PretendHands(), []
    mate = m.Mate(user.confirm, lambda: UI, hands, pin=lambda text, stays=0: shown.append((text, stays)))
    for opened in (True, False):
        assert (await mate.answer({"do": "decky_plugin", "name": "Decky LSFG-VK", "remedy": "disable_vkbasalt"}))["opened"] is opened
    assert shown == [(UI["remedy_disable_vkbasalt"], m.STEPS_STAY_S)] * 2


@pytest.mark.parametrize("state,word", [("draws pictures", "runs without"), ("does nothing at all", "hangs again"), ("", "runs without"), ("works, but", "not seen")])
async def test_a_try_that_hangs_is_not_a_success(monkeypatch, state, word):
    monkeypatch.setattr(m, "TRY_WAIT_S", 1)
    ran = []
    hands = m.PretendHands()
    hands.options[1145360] = "~/.lsfg %command%"

    def sessions(appid):
        ran.append(1)
        return [(time.time() - 60, None)] if len(ran) > 1 else []
    mate = m.Mate(User(True).confirm, lambda: UI, hands, lambda: LIBRARY, sessions=sessions, does=lambda appid: {"state": state})
    assert word in (await mate.answer({"do": "launch_options", "name": "Hades", "action": "try_without"}))["result"]


@pytest.mark.parametrize("before", ["~/.lsfg %command%", ""])
async def test_the_remedy_sets_its_own_launch_options_and_everything_can_be_put_back(tmp_path, monkeypatch, before):
    monkeypatch.setattr(m, "TRY_WAIT_S", 1)
    hands, user, during = m.PretendHands(), User(True, True, True), []
    hands.options[1145360] = before
    do = hands.do

    async def watched(action, **values):
        if action == "start":
            during.append(hands.options[1145360])
        return await do(action, **values)
    hands.do = watched
    mate = m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, notes=tmp_path / "n.json")
    call = {"do": "launch_options", "name": "Hades", "remedy": "disable_vkbasalt"}
    assert (await mate.answer({**call, "action": "try_without"}))["done"]
    assert during == [m.INSTEAD["disable_vkbasalt"]] and hands.options[1145360] == before
    assert (await mate.answer({**call, "action": "remove"}))["done"] and hands.options[1145360] == m.INSTEAD["disable_vkbasalt"]
    assert (await mate.answer({"do": "launch_options", "name": "Hades", "action": "put_back"}))["done"] and hands.options[1145360] == before
    assert "%command%" not in user.asked[0] and user.asked[0] != user.asked[1]


async def test_a_try_of_the_remedy_that_was_cut_off_is_put_right_later(tmp_path):
    hands = m.PretendHands()
    hands.options[1145360] = m.INSTEAD["disable_vkbasalt"]
    (tmp_path / "n.json").write_text(json.dumps({"1145360": {"title": "Hades", "options": "~/.lsfg %command%", "why": "try", "instead": m.INSTEAD["disable_vkbasalt"]}}))
    await m.Mate(User().confirm, lambda: UI, hands, lambda: LIBRARY, notes=tmp_path / "n.json").give_back()
    assert hands.options[1145360] == "~/.lsfg %command%"


@pytest.mark.parametrize("call", [{"do": "decky_plugin", "remedy": "disable_vkbasalt"}, {"do": "launch_options", "name": "Hades", "action": "try_without", "remedy": "disable_vkbasalt"}])
async def test_a_hanging_game_is_closed_before_anything_is_repaired(call):
    user, hands = User(), m.PretendHands()
    result = await m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, running=lambda: {1145360: "Hades"}).answer(call)
    assert result["done"] is False and "stop_game" in result["reason"] and not user.asked and hands.opened is None


async def test_frame_generation_is_really_switched_off(tmp_path, monkeypatch):
    """It is loaded without its launch options as well."""
    monkeypatch.setattr(m, "TRY_WAIT_S", 1)
    hands, user, during = m.PretendHands(), User(True, True), []
    hands.options[1145360] = "~/.lsfg %command%"
    do = hands.do

    async def watched(action, **values):
        if action == "start":
            during.append(hands.options[1145360])
        return await do(action, **values)
    hands.do = watched
    mate = m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, notes=tmp_path / "n.json")
    await mate.answer({"do": "launch_options", "name": "Hades", "action": "try_without"})
    assert during == ["DISABLE_LSFGVK=1 %command%"] and hands.options[1145360] == "~/.lsfg %command%"
    result = await mate.answer({"do": "launch_options", "name": "Hades", "action": "remove"})
    assert hands.options[1145360] == "DISABLE_LSFGVK=1 %command%" and "lsfg" in result["now"] and all("LSFG-VK" in asked for asked in user.asked)


async def test_a_game_that_closes_slowly_ends_the_question_about_force(monkeypatch):
    monkeypatch.setattr(m, "STOP_WAIT_S", 1)
    hands, asked, forced = m.PretendHands(), [], []
    do = hands.do

    async def slow(action, **values):
        if action == "stop":
            forced.append(values.get("force", False))
            return dict(hands.state)
        return await do(action, **values)
    hands.do = slow

    async def confirm(text):
        asked.append(text)
        if len(asked) == 2:
            asyncio.get_running_loop().call_later(0.3, hands.state.update, {"game": None})
            await asyncio.sleep(30)          # nobody answers
        return True
    result = await m.Mate(confirm, lambda: UI, hands).answer({"do": "stop_game"})
    assert result["done"] is True and "closed" in result["now"] and len(asked) == 2 and forced == [False]


async def test_a_closed_game_is_closed_even_if_steam_goes_on_naming_it(monkeypatch):
    monkeypatch.setattr(m, "STOP_WAIT_S", 2)
    there, hands, user = {1145360: "Hades"}, m.PretendHands(), User(True, True)
    do = hands.do

    async def stale(action, **values):
        if action == "stop":
            there.clear()                   # the game goes, Steam's word for it stays
            return dict(hands.state)
        return await do(action, **values)
    hands.do = stale
    result = await m.Mate(user.confirm, lambda: UI, hands, lambda: LIBRARY, running=lambda: dict(there)).answer({"do": "stop_game"})
    assert result == {"done": True, "now": "Hades was closed"} and len(user.asked) == 1 and hands.state["game"] == "Hades"
