"""The Decky plugin's backend with a stand-in for Decky and for the deck-o-tron command."""
import asyncio
import importlib.util
import json
import time
import os
import shutil
import sys
import tempfile
import types
import zipfile
from pathlib import Path

import pytest

REAL_ASYNCIO, REAL_SLEEP = asyncio, asyncio.sleep

ROOT = Path(__file__).resolve().parent.parent
PROGRAM = """#!/bin/sh
here=$(dirname "$0"); echo "$*" >> "$here/calls"; env > "$here/env"
case "$1" in
  state) cat "$here/state" 2>/dev/null || echo off ;;
  start) echo awake > "$here/state" ;;
  stop) echo off > "$here/state" ;;
  account) echo '{"installed": true, "signed_in": false}' ;;
  login) echo '{"event": "links", "deck": "d", "phone": "p"}'
         while read -r code; do echo "$code" > "$here/code"; echo '{"event": "done", "ok": true, "text": ""}'; exit 0; done; echo gone > "$here/ended" ;;
  logout) [ ! -f "$here/stuck" ] ;;
  notes) cat "$here/notes" ;;
  forget) [ "$2" = all ] && echo '[]' > "$here/notes"; [ "$2" = 7 ] && exit 2; cat "$here/notes" ;;
  brain) if [ -n "$2" ]; then read -r wish; echo "$wish" > "$here/wish"; echo '{}'; else echo '{"kind": "own"}'; fi ;;
  phone-key) echo '{"event": "link", "link": "http://10.0.0.5:1/x#y"}'; while [ ! -f "$here/sent" ]; do sleep 0.05; done; echo '{"event": "key", "key": "sk-ant-geheim"}' ;;
  describe) if [ -f "$here/dev" ]; then echo '{"settings": {"trace": "on"}}'; else echo '{"settings": {"color": "blue"}}'; fi ;;
  workshop) echo '{"address": "10.0.0.5:8124", "device": "abcdef", "new": {"version": "99.0.0", "url": "http://10.0.0.5:8124/x.zip", "sha256": "0"}}' ;;
  setup) cat "$here/progress"; echo "$(cat "$here/VERSION")" > "$here/setup-of"; [ -f "$here/broken" ] && exit 1; exit 0 ;;
  set) [ "$2" = language=de-DE ] && exit 0; [ "$2" = color=blue ] || { echo "not possible" >&2; exit 2; } ;;
esac
"""


@pytest.fixture
async def deck(tmp_path, monkeypatch):
    errors, events, plugins = [], [], []
    short = tempfile.mkdtemp(dir="/tmp", prefix="dot-")         # unix sockets allow only short paths

    async def emit(*event):
        events.append(event)
    monkeypatch.setitem(sys.modules, "decky", types.SimpleNamespace(
        DECKY_PLUGIN_DIR=str(tmp_path / "plugin"), DECKY_USER_HOME=str(tmp_path), DECKY_USER="deck", emit=emit, events=events, DECKY_PLUGIN_SETTINGS_DIR=str(tmp_path / "settings"),
        logger=types.SimpleNamespace(error=lambda *a: errors.append(a))))
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI123")

    def load():
        spec = importlib.util.spec_from_file_location("deckotron_plugin", ROOT / "plugin/main.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        monkeypatch.setattr(module.asyncio, "sleep", lambda _: REAL_SLEEP(0.01))
        monkeypatch.setattr(module, "HUB", Path(short) / "hub")
        plugins.append(module.Plugin())
        return plugins[-1]
    folder = tmp_path / ".local/share/deck-o-tron/app"

    def install():
        folder.mkdir(parents=True)
        (folder / "deck-o-tron").write_text(PROGRAM)
        (folder / "deck-o-tron").chmod(0o755)
    yield load, install, folder, errors
    for plugin in plugins:
        await plugin._unload()
    shutil.rmtree(short)


async def test_without_the_program_it_says_so(deck):
    plugin = deck[0]()
    assert await plugin.state() == "missing" and await plugin.describe() is None
    await plugin._main()
    await plugin._uninstall()


async def test_on_off_and_back_after_a_restart(deck):
    load, install, folder, _ = deck
    install()
    assert await load().switch(True) == "awake"
    (folder / "state").write_text("off")            # the Deck was restarted
    await load()._main()
    assert await load().state() == "awake"
    assert await load().switch(False) == "off"
    await load()._main()
    assert await load().state() == "off"


async def test_it_also_comes_back_if_it_was_not_started_with_the_switch(deck):
    load, install, folder, _ = deck
    install()
    (folder / "state").write_text("awake")          # started over SSH, the plugin only sees it running
    await load().state()
    (folder / "state").write_text("off")            # the Deck was restarted
    await load()._main()
    assert await load().state() == "awake"


async def test_switched_off_stays_off_even_if_somebody_starts_it_once(deck):
    load, install, folder, _ = deck
    install()
    await load().switch(False)
    (folder / "state").write_text("awake")
    await load().state()
    (folder / "state").write_text("off")
    await load()._main()
    assert await load().state() == "off"


async def test_a_restart_of_decky_alone_does_not_interrupt_a_conversation(deck):
    load, install, folder, _ = deck
    install()
    await load().switch(True)
    await load()._main()
    assert (folder / "calls").read_text().split().count("start") == 1


async def test_settings_and_a_refused_one(deck):
    load, install, folder, errors = deck
    install()
    assert (await load().change("color", "blue"))["settings"] == {"color": "blue"}
    assert await load().change("voice", "; rm -rf /") is not None and "not possible" in str(errors)
    assert "set voice=; rm -rf /" in (folder / "calls").read_text()       # one argument, never a shell


async def until(condition):
    async with REAL_ASYNCIO.timeout(3):
        while not condition():
            await REAL_SLEEP(0.01)


async def linked(plugin):
    async with REAL_ASYNCIO.timeout(3):
        while "links" not in await plugin.login_state():
            await REAL_SLEEP(0.01)


async def test_signing_in_with_a_code_restarts_a_running_brain(deck):
    load, install, folder, _ = deck
    install()
    plugin, events = load(), sys.modules["decky"].events
    assert await plugin.account() == {"installed": True, "signed_in": False}
    await plugin.switch(True)
    await plugin.login_start()
    await linked(plugin)
    assert (await plugin.login_state())["links"] == {"event": "links", "deck": "d", "phone": "p"} and events == []     # Decky logs events
    await plugin.login_code(" abc#\n def ")
    await until(lambda: (folder / "calls").read_text().split().count("start") == 2)
    assert (folder / "code").read_text() == "abc#def\n" and events[-1][1]["event"] == "done"
    await until(lambda: plugin._login[1].done())
    said = await plugin.login_state()
    assert said["done"]["ok"] and not said["running"] and "links" not in said


async def test_the_code_is_never_logged_and_closing_ends_the_sign_in(deck):
    load, install, folder, errors = deck
    install()
    plugin = load()
    await plugin.login_start()
    await linked(plugin)
    await plugin.login_stop()
    assert await plugin.login_state() == {"running": False}
    assert (folder / "ended").exists() and errors == []
    await plugin.login_code("late")


async def test_work_from_the_brain_reaches_steam_and_the_result_comes_back(deck):
    """Real hub and real plugin backend; only Steam's side is played."""
    from deckotron.mate import Hub, Mate, NoHands, Refused
    plugin, events = deck[0](), sys.modules["decky"].events
    mate = Mate(None, None)
    async with Hub(plugin._work.__globals__["HUB"], mate):
        plugin._hub = REAL_ASYNCIO.create_task(plugin._work())
        await until(lambda: not isinstance(mate.hands, NoHands))
        asked = REAL_ASYNCIO.create_task(mate.hands.do("apply", frame_rate=40))
        await until(lambda: events)
        name, number, action, values = events.pop()
        assert (name, action, values) == ("hands", "apply", {"frame_rate": 40})
        await plugin.hands_done(number, {"frame_rate": 40}, "")
        assert await asked == {"frame_rate": 40}
        failing = REAL_ASYNCIO.create_task(mate.hands.do("read"))
        await until(lambda: events)
        await plugin.hands_done(events.pop()[1], None, "store not found")
        with pytest.raises(Refused, match="store not found"):
            await failing


async def test_deckys_own_libraries_are_not_handed_down(deck):
    load, install, folder, _ = deck
    install()
    await load().state()
    env = (folder / "env").read_text()
    assert "LD_LIBRARY_PATH" not in env and "XDG_RUNTIME_DIR=/run/user/" in env


def test_the_manifest_names_match_and_ask_for_no_root():
    manifest = json.loads((ROOT / "plugin/plugin.json").read_text())
    assert manifest["name"] == "Deck-o-Tron" and manifest["flags"] == [] and manifest["api_version"] == 1


async def test_a_game_starts_and_ends_through_hub_and_plugin(deck):
    """The whole way from the tool call to Steam's side. The number of the game must not be taken for the number of the message."""
    from deckotron.mate import Hub, Mate, NoHands
    plugin, playing = deck[0](), {"game": None}

    async def yes(_):
        return True
    mate = Mate(yes, lambda: {"ask_start": "{game}?", "ask_stop": "{game}?"}, library=lambda: {2345678912: "Moonlighter"})
    async with Hub(plugin._work.__globals__["HUB"], mate):
        plugin._hub = REAL_ASYNCIO.create_task(plugin._work())
        await until(lambda: not isinstance(mate.hands, NoHands))
        events, orders = sys.modules["decky"].events, []

        async def told(**request):
            asked = REAL_ASYNCIO.create_task(mate.answer(request))
            while not asked.done():
                await until(lambda: events or asked.done())
                if events:
                    _, number, action, values = events.pop(0)
                    if action != "read":
                        orders.append((action, values))
                        playing["game"] = "Moonlighter" if action == "start" else None
                    await plugin.hands_done(number, playing, "")
            return asked.result()
        assert await told(do="start_game", name="Moonlighter") == {"done": True, "now": "Moonlighter is running"}
        assert await told(do="stop_game") == {"done": True, "now": "Moonlighter was closed"}
        assert orders == [("start", {"game_id": "10074614213990416384"}), ("stop", {"game": "Moonlighter"})]


def test_the_plugin_never_uses_steams_calls_that_delete_or_move():
    """Steam's uninstall call can delete without asking. Whoever needs it has to change this test on purpose."""
    source = "".join(file.read_text() for file in (ROOT / "plugin/src").glob("*.ts*"))
    assert not any(word in source for word in ("Uninstall", "InstallFolder", "FormatStorage", "RemoveInstall"))


PART = '{"event": "part", "name": "models/x", "note": "", "done": 5, "all": 10}'


def pack(tmp_path, version, progress=PART + "\n", **files):
    """The program as the ZIP of the plugin brings it."""
    (tmp_path / "plugin/dist").mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(tmp_path / "plugin/dist/app.zip", "w") as z:
        z.writestr("deck-o-tron", PROGRAM)
        z.writestr("VERSION", version)
        z.writestr("progress", progress)
        z.writestr("src/deckotron/new.py", version)
        for language in ("de-DE", "en-US"):
            z.writestr(f"src/deckotron/locales/{language}.json", json.dumps({"ui": {"setup": language}}))
        for name, text in files.items():
            z.writestr(name, text)


def told():
    return [e[1]["event"] for e in sys.modules["decky"].events if e[0] == "setup"]


async def test_setup_unpacks_the_program_takes_steams_language_and_reports(deck, tmp_path):
    load, _, folder, _ = deck
    pack(tmp_path, "1 aaa")
    plugin = load()
    assert await plugin.state() == "missing" and (await plugin.texts("de-DE"))["setup"] == "de-DE" and (await plugin.texts("xx"))["setup"] == "en-US"
    await plugin.setup("de-DE")
    await until(lambda: "done" in told())
    assert told() == ["part", "done"] and "set language=de-DE" in (folder / "calls").read_text()
    assert await plugin.state() == "off" and "start" not in (folder / "calls").read_text().split()      # it waits for the switch


async def test_an_updated_plugin_brings_its_program_and_keeps_the_users_things(deck, tmp_path):
    load, _, folder, _ = deck
    pack(tmp_path, "1 aaa", **{"src/deckotron/old.py": "x"})
    first = load()
    await first.setup("de-DE")
    await until(lambda: "done" in told())
    (folder / "runtime").mkdir()
    (folder / "runtime/settings.json").write_text("mine")
    await first.switch(True)
    pack(tmp_path, "2 bbb")
    (folder / "calls").write_text("")
    await load()._main()
    await until(lambda: "start" in (folder / "calls").read_text().split())
    assert (folder / "VERSION").read_text() == "2 bbb" and not (folder / "src/deckotron/old.py").exists()
    assert (folder / "runtime/settings.json").read_text() == "mine" and "language" not in (folder / "calls").read_text()


async def test_a_program_for_development_is_never_replaced(deck, tmp_path):
    load, install, folder, _ = deck
    install()
    pack(tmp_path, "9 zzz")
    await load()._main()
    assert not (folder / "VERSION").exists() and not (folder / "src").exists()


@pytest.mark.parametrize("last,reason", [('{"event": "failed", "text": "no space", "reason": "space"}', "space"), (PART, "unknown")])
async def test_a_failed_setup_says_why_and_can_be_tried_again(deck, tmp_path, last, reason):
    load, _, folder, _ = deck
    pack(tmp_path, "1 aaa", last + "\n", broken="yes")
    plugin = load()
    await plugin.setup("en-US")
    await until(lambda: "failed" in told())
    event = sys.modules["decky"].events[-1][1]
    await until(lambda: plugin._setup.done())
    assert event["reason"] == reason and await plugin.progress() == event       # a menu opened later still learns why
    (folder / "broken").unlink()
    await plugin.setup("en-US")
    await until(lambda: "done" in told())


async def test_without_our_zip_setup_fails_in_words(deck):
    plugin = deck[0]()
    await plugin.setup("en-US")
    await until(lambda: told() == ["failed"])


def release(tag="v0.7.0", **changes):
    """The parts of GitHub's answer that matter, as it looked for a real release on 2026-12-30."""
    name = f"Deck-o-Tron-{tag.removeprefix('v')}.zip"
    return {"tag_name": tag, "assets": [{"name": name + ".sha256", "digest": "sha256:" + "1" * 64}, {"name": name, "digest": "sha256:" + "a" * 64} | changes]}


def github(plugin, monkeypatch, tmp_path, *answers, installed="0.6.0"):
    (tmp_path / "plugin").mkdir(exist_ok=True)
    (tmp_path / "plugin/package.json").write_text(json.dumps({"version": installed}))
    asked, left = [], list(answers)

    async def fetch(url):
        asked.append(url)
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()
    monkeypatch.setitem(type(plugin).update.__globals__, "fetch", fetch)
    return asked


async def test_a_new_version_is_found_and_github_is_asked_once_a_day(deck, tmp_path, monkeypatch):
    plugin = deck[0]()
    asked = github(plugin, monkeypatch, tmp_path, release(), release("v0.10.0"))
    found = await plugin.update()
    assert found == {"installed": "0.6.0", "reached": True, "new": {
        "version": "0.7.0", "sha256": "a" * 64, "url": "https://github.com/rewulff/deck-o-tron/releases/download/v0.7.0/Deck-o-Tron-0.7.0.zip"}}
    assert await plugin.update() == found and len(asked) == 1
    assert (await plugin.update(True))["new"]["version"] == "0.10.0" and len(asked) == 2       # the button asks at once
    (tmp_path / "plugin/package.json").write_text('{"version": "0.10.0"}')                      # after the update it is not offered again
    assert (await plugin.update())["new"] is None and len(asked) == 2


@pytest.mark.parametrize("answer", [release("v0.6.0"), release("v0.5.9"), release("nightly"), release(digest=None), release(digest="sha256:zz"),
                                    release(name="other.zip"), {"tag_name": "v0.7.0", "assets": []}, {}])
async def test_nothing_is_offered_that_is_not_newer_or_cannot_be_checked(deck, tmp_path, monkeypatch, answer):
    plugin = deck[0]()
    github(plugin, monkeypatch, tmp_path, answer)
    assert await plugin.update() == {"installed": "0.6.0", "reached": True, "new": None}


@pytest.mark.parametrize("answer", [OSError("404"), b"<html>", b"[]"])
async def test_without_github_it_says_so_and_keeps_what_it_knew(deck, tmp_path, monkeypatch, answer):
    plugin = deck[0]()
    asked = github(plugin, monkeypatch, tmp_path, release(), answer, answer)
    await plugin.update()
    after = await plugin.update(True)
    assert after["reached"] is False and after["new"]["version"] == "0.7.0" and len(asked) == 2
    await plugin.update()
    assert len(asked) == 2                      # and does not try again every time the menu opens


async def test_signing_out_switches_it_off_and_a_failure_changes_nothing(deck):
    load, install, folder, _ = deck
    install()
    plugin = load()
    await plugin.switch(True)
    (folder / "stuck").touch()
    assert await plugin.logout() is False and await plugin.state() == "awake"
    (folder / "stuck").unlink()
    assert await plugin.logout() is True and await plugin.state() == "off"
    await load()._main()                    # and it stays off after a restart
    assert await load().state() == "off"
    await sign_in(load())                   # but the next sign-in brings it back, because it was on
    assert await load().state() == "awake"


async def sign_in(plugin):
    events = sys.modules["decky"].events
    await plugin.login_start()
    await linked(plugin)
    await plugin.login_code("abc#def")
    await until(lambda: events and events[-1][1]["event"] == "done" and plugin._login[1].done())
    return events[-1][1]


async def test_the_first_sign_in_wakes_it_up_but_not_if_the_user_has_switched_it_off(deck):
    load, install, folder, _ = deck
    install()
    assert (await sign_in(load()))["wakes"] is True and await load().state() == "awake"
    await load().switch(False)
    assert "wakes" not in await sign_in(load()) and await load().state() == "off"


async def test_the_menu_shows_notes_and_deletes_them(deck):
    load, install, folder, _ = deck
    assert await load().notes() == []
    install()
    (folder / "notes").write_text('[{"id": 1, "text": "Der Code ist 4711", "game": "Hades"}]')
    assert (await load().notes())[0]["text"] == "Der Code ist 4711"
    assert len(await load().forget("7")) == 1                       # refused: what is there is still shown
    assert await load().forget("all") == [] and "forget all" in (folder / "calls").read_text()


async def test_another_brain_starts_a_new_conversation_and_the_key_is_in_no_command_line(deck):
    load, install, folder, errors = deck
    assert (await load().brain())["kind"] == "claude"
    install()
    plugin = load()
    await plugin.switch(True)
    assert await plugin.use_brain({"kind": "own", "address": "http://10.0.0.5/v1", "model": "m", "key": "geheim"}) == {}
    calls = (folder / "calls").read_text()
    assert calls.split().count("start") == 2 and "geheim" not in calls + str(errors) + (folder / "env").read_text() and "geheim" in (folder / "wish").read_text()
    assert (await plugin.brain())["kind"] == "own"


async def test_the_first_brain_that_is_chosen_wakes_it_but_not_against_the_switch(deck):
    load, install, folder, _ = deck
    install()
    plugin, wish = load(), {"kind": "anthropic", "address": "", "model": "m", "key": "geheim"}
    assert await plugin.use_brain(wish) == {} and await plugin.state() == "awake"
    await plugin.switch(False)
    assert await plugin.use_brain(wish) == {} and await plugin.state() == "off"


async def test_a_key_from_the_phone_reaches_the_program_and_never_the_menu(deck):
    load, install, folder, errors = deck
    install()
    plugin = load()
    await plugin.phone_key_start("anthropic")
    while not (said := await plugin.phone_key_state()):
        await REAL_SLEEP(0.02)
    assert said == {"link": "http://10.0.0.5:1/x#y"}
    (folder / "sent").touch()
    while "link" in (said := await plugin.phone_key_state()):
        await REAL_SLEEP(0.02)
    assert said == {"got": "heim"}
    assert await plugin.use_brain({"kind": "anthropic", "address": "", "model": "", "key": "", "phone": True}) == {}
    assert json.loads((folder / "wish").read_text())["key"] == "sk-ant-geheim" and "geheim" not in (folder / "calls").read_text() + str(errors) + str(sys.modules["decky"].events)
    await plugin.phone_key_stop()
    assert await plugin.phone_key_state() == {}


async def test_in_the_developer_mode_new_versions_come_from_the_connected_computer(deck, monkeypatch, tmp_path):
    load, install, folder, _ = deck
    install()
    (tmp_path / "plugin").mkdir(exist_ok=True)
    (tmp_path / "plugin/package.json").write_text('{"version": "0.1.0"}')
    plugin, asked = load(), []

    async def fetch(url):
        asked.append(url)
        raise OSError
    monkeypatch.setitem(plugin.update.__globals__, "fetch", fetch)
    (folder / "dev").touch()
    told = await plugin.update(True)
    assert told["new"]["version"] == "99.0.0" and told["from"] == "10.0.0.5:8124" and told["reached"] and not asked
    (folder / "dev").unlink()
    told = await plugin.update(True)
    assert told["new"] is None and "from" not in told and len(asked) == 1


async def test_old_records_go_even_if_the_program_is_off(deck):
    load, install, folder, _ = deck
    install()
    (folder / "runtime/trace").mkdir(parents=True)
    old, new = folder / "runtime/trace/2026-12-01.jsonl", folder / "runtime/trace/2026-12-30.jsonl"
    old.write_text("{}"), new.write_text("{}")
    os.utime(old, (time.time() - 8 * 86400,) * 2)
    plugin = load()
    await plugin._main()
    assert not old.exists() and new.exists()
