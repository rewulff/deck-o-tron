"""Facts from a fake Deck: files as SteamOS lays them out."""
import struct

import pytest

from deckotron.deck import status as s


@pytest.fixture
def deck(tmp_path):
    def write(path, text):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text if isinstance(text, bytes) else str(text).encode())
    bat = "sys/class/power_supply/BAT1/"
    for name, value in {"capacity": 58, "status": "Discharging\n", "current_now": 1_200_000, "voltage_now": 8_000_000, "charge_now": 2_000_000}.items():
        write(bat + name, value)
    write("sys/class/hwmon/hwmon3/name", "nvme\n")
    write("sys/class/hwmon/hwmon3/temp1_input", 40000)
    write("sys/class/hwmon/hwmon5/name", "k10temp\n")
    write("sys/class/hwmon/hwmon5/temp1_input", 73600)
    steam = "home/.local/share/Steam/"
    write(steam + "steamapps/libraryfolders.vdf", f'"path" "{tmp_path}/sd"')
    write(steam + "steamapps/appmanifest_1.acf", '"appid" "1145360"\n"name" "Hades"')
    write(steam + "steamapps/appmanifest_2.acf", '"appid" "2"\n"name" "Proton 11.0"')
    write("sd/steamapps/appmanifest_3.acf", '"appid" "620"\n"name" "Portal 2"')
    entry = b"\x000\x00\x02appid\x00" + struct.pack("<I", 2345678912) + b"\x01AppName\x00Moonlighter\x00\x01Exe\x00x\x00\x08"
    write(steam + "userdata/7/config/shortcuts.vdf", b"\x00shortcuts\x00" + entry + b"\x08\x08")
    write("proc/uptime", "7200.0 1.0")
    write("proc/99/cmdline", b"reaper\0SteamLaunch\0AppId=2345678912\0--\0game")
    write("proc/99/stat", "99 (a) b) S " + " ".join(["0"] * 18) + f" {__import__('os').sysconf('SC_CLK_TCK') * 3600} 0")
    return tmp_path, write


def facts(tmp_path, app=2345678912):
    return s.status(tmp_path, tmp_path / "home", {"GAMESCOPE_FOCUSED_APP": app, "GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK": 60, "GAMESCOPE_FPS_LIMIT": 0})


def test_all_facts(deck):
    f = facts(deck[0])
    assert f["battery"] == {"percent": 58, "state": "Discharging", "draw_watts": 9.6, "remaining": "1 h 40 min"}
    assert f["temperature_celsius"] == 74
    assert f["display"] == {"refresh_hz": 60, "frame_limit": "none"}
    assert f["running_game"] == {"name": "Moonlighter", "session": "1 h 0 min"}
    assert f["installed_games"] == ["Hades", "Moonlighter", "Portal 2"]


def test_on_the_charger_there_is_no_invented_remaining_time(deck):
    tmp_path, write = deck
    write("sys/class/power_supply/BAT1/status", "Not charging")
    write("sys/class/power_supply/BAT1/current_now", 0)
    write("sys/class/power_supply/ACAD/online", 1)
    battery = facts(tmp_path)["battery"]
    assert battery["remaining"] == "not running on battery" and battery["charger_connected"] is True
    assert "charge limit" in battery["state"]


def test_the_steam_menu_is_not_a_game_and_an_unknown_game_is_not_guessed(deck):
    assert facts(deck[0], app=769)["running_game"] is None
    assert facts(deck[0], app=5)["running_game"]["name"] == "a game I cannot name"


def test_missing_sensors_are_left_out(tmp_path):
    f = s.status(tmp_path, tmp_path, {})
    assert "temperature_celsius" not in f and "display" not in f and f["battery"] == {} and f["installed_games"] == []


def test_storage_names_the_big_and_the_forgotten_games(deck):
    tmp_path, write = deck
    now, manifest = 1_800_000_000, '"appid" "{}"\n"name" "{}"\n"LastPlayed" "{}"\n"SizeOnDisk" "{}"\n"InstalledDepots" {{ "size" "5" "name" "x" }}'
    steam = "home/.local/share/Steam/steamapps/"
    for path, *values in ((steam + "appmanifest_1.acf", 1145360, "Hades", now - 86400, 14_100_000_000),
                          (steam + "appmanifest_2.acf", 2, "Proton 11.0", 0, 99_000_000_000),
                          ("sd/steamapps/appmanifest_3.acf", 620, "Portal 2", now - 400 * 86400, 15_000_000_000),
                          ("sd/steamapps/appmanifest_4.acf", 4, "Never", 0, 2_000_000_000), ("sd/steamapps/appmanifest_5.acf", 5, "Odd", "", "")):
        write(path, manifest.format(*values))
    report = s.storage(tmp_path / "home", now)
    assert [g["name"] for g in report["biggest_games"]] == ["Portal 2", "Hades", "Never", "Odd"]
    idle = report["not_played_for_a_year"]
    assert (idle["games"], idle["gb"]) == (3, 17) and [g["name"] for g in idle["biggest"]] == ["Portal 2", "Never", "Odd"]
    assert idle["biggest"][1]["last_played"] == "unknown" and len(report["drives"]) == 2 and report["drives"][0]["drive"] == "internal storage"


def test_a_library_folder_that_is_gone_or_listed_twice_does_no_harm(deck):
    tmp_path, write = deck
    write("home/.local/share/Steam/steamapps/libraryfolders.vdf", f'"path" "{tmp_path}/sd"\n"path" "{tmp_path}/home/.local/share/Steam"\n"path" "/gone"')
    assert len(s.storage(tmp_path / "home")["drives"]) == 2 and sorted(s.library(tmp_path / "home").values()) == ["Hades", "Moonlighter", "Portal 2"]
