"""Whether a running game still does something, from a pretended /proc."""
import os

import pytest

from deckotron.deck import hang
from deckotron.deck import trouble as t

TICKS = os.sysconf("SC_CLK_TCK")


class Proc:
    def __init__(self, root):
        self.root = root

    def process(self, pid, parent, cpu_s=0.0, gfx_ms=None, state="S", command="game", maps="", client=None):
        folder = self.root / "proc" / str(pid)
        (folder / "fdinfo").mkdir(parents=True, exist_ok=True)
        (folder / "stat").write_text(f"{pid} (a (b) c) {state} {parent} " + "0 " * 9 + f"{int(cpu_s * TICKS)} 0 " + "0 " * 20)
        (folder / "cmdline").write_text(command.replace(" ", "\0"))
        (folder / "maps").write_text(maps)
        if gfx_ms is not None:
            for fd in (5, 6):           # the same client, open twice
                (folder / f"fdinfo/{fd}").write_text(f"pos:\t0\ndrm-client-id:\t{client or pid}\ndrm-engine-gfx:\t{int(gfx_ms * 1e6)} ns\ndrm-engine-compute:\t0 ns\n")


@pytest.fixture
def proc(tmp_path):
    p = Proc(tmp_path)
    p.process(10, 1, command="reaper SteamLaunch AppId=620 -- game")
    p.process(11, 10, 1, 100, maps="7f r-xp /home/deck/.local/lib/libvkbasalt.so\n7f r-xp /home/deck/.local/lib/liblsfg-vk-layer.so\n")
    p.process(12, 11, 1)
    p.process(99, 1, 500, 90000, command="reaper SteamLaunch AppId=6200 -- other", maps="7f /usr/lib/libMangoHud.so")
    return p


@pytest.mark.parametrize("cpu,gfx,state", [(1, 100, "does nothing"), (1.01, 101, "does nothing"), (1.07, 100, "does nothing"), (1.3, 100, "works"), (3, 100, "works"), (3, 160, "draws"), (1.1, 160, "draws")])
def test_what_it_does_is_told_from_processor_and_graphics(proc, cpu, gfx, state):
    does = hang.watch(620, proc.root, 2, lambda _: proc.process(11, 10, cpu, gfx))
    assert does["state"].startswith(state)


def test_the_same_client_counts_once(proc):
    assert hang.watch(620, proc.root, 1, lambda _: proc.process(11, 10, 1, 150))["graphics_ms_per_second"] == 50


def test_only_the_processes_of_this_game_count(proc):
    assert sorted(hang.processes(620, proc.root)) == [10, 11, 12]
    does = hang.watch(620, proc.root, 1, lambda _: proc.process(99, 1, 900, 99000, command="reaper SteamLaunch AppId=6200"))
    assert does["state"].startswith("does nothing") and "MangoHud" not in does["add_ons_loaded"]


def test_a_game_that_steam_has_paused_does_not_hang(proc):
    for pid, parent in ((11, 10), (12, 11)):
        proc.process(pid, parent, state="T")
    assert hang.watch(620, proc.root, 1, lambda _: None)["state"] == "paused"


def test_a_game_that_is_not_there(proc):
    assert hang.watch(7, proc.root, 1, lambda _: None) == {}


def test_a_game_from_another_launcher_is_not_called_hanging(proc):
    added = 2679168736
    proc.process(20, 1, command=f"reaper SteamLaunch AppId={added} -- heroic")
    proc.process(21, 20, 1, 5)
    assert hang.watch(added, proc.root, 1, lambda _: None)["state"].startswith("cannot be told")
    assert hang.watch(added, proc.root, 1, lambda _: proc.process(21, 20, 2, 500))["state"].startswith("draws")


@pytest.mark.parametrize("seconds,state", [(5, "cannot be told yet"), (30, "does nothing")])
def test_a_game_that_has_only_just_started_is_not_called_hanging(proc, monkeypatch, seconds, state):
    monkeypatch.setattr(hang.status, "playing_since", lambda appid, root: seconds / 3600)
    assert hang.watch(620, proc.root, 1, lambda _: None)["state"].startswith(state)


def test_a_game_without_a_picture_is_found_all_the_same(proc):
    assert hang.running({620: "Portal 2"}, proc.root) == {620: "Portal 2", 6200: "the game"}


@pytest.fixture
def running(proc, monkeypatch):
    log = proc.root / ".local/share/Steam/logs"
    log.mkdir(parents=True)
    (log / "gameprocess_log.txt").write_text('[2026-12-30 05:00:00] AppID 620 adding PID 10 as a tracked process "game')
    (proc.root / "proc/uptime").write_text("1000 0")
    monkeypatch.setattr(t.status, "playing_since", lambda appid, root: 0.1)

    def facts(state, add_ons=()):
        return t.facts(proc.root, 620, root=proc.root, watch=lambda appid, root: {"state": state, "add_ons_loaded": list(add_ons)})
    return facts


def test_a_hanging_game_is_closed_first(running):
    facts = running("does nothing at all: it hangs")
    steps = t.next_steps(facts, {})
    assert facts["it_hangs"] and "cause_found_in_the_log" not in facts and steps[0]["tool"] == "stop_game" and "game_check_files" not in [s.get("topic") for s in steps]


def test_the_known_pair_of_add_ons_is_named_and_its_remedy_opened(running):
    facts = running("does nothing at all: it hangs", ["frame generation (LSFG-VK)", "vkBasalt"])
    assert "vkBasalt" in facts["cause_found_in_the_log"] and [s.get("tool") for s in t.next_steps(facts, {})][:3] == ["stop_game", "decky_plugin", "launch_options"] and t.next_steps(facts, {})[1]["remedy"] == "disable_vkbasalt"


@pytest.mark.parametrize("state", ["works, but draws nothing", "draws pictures, so it is not frozen", "paused", "cannot be told: it was"])
def test_a_game_that_still_does_something_is_not_closed(running, state):
    facts = running(state, ["frame generation (LSFG-VK)", "vkBasalt"])
    assert "it_hangs" not in facts and "cause_found_in_the_log" not in facts and not any(s.get("tool") for s in t.next_steps(facts, {}))
