"""Facts about this Steam Deck, read-only: /sys, /proc, X properties of gamescope and Steam's own lists. Standard library only.

Never writes, never asks for root. A fact that cannot be read is left out, so the model says it does not know.
"""
import os
import re
import struct
import subprocess
import time
from contextlib import suppress
from pathlib import Path

STEAM_UI = 769
NOT_GAMES = re.compile(r"^(Proton|Steam Linux Runtime|Steamworks|SteamVR)", re.I)


def is_deck(root: Path = Path("/")) -> bool:
    with suppress(OSError):
        return (root / "sys/devices/virtual/dmi/id/product_name").read_text().strip() in ("Jupiter", "Galileo")
    return False


def system(root: Path = Path("/")) -> str:
    """SteamOS and its version, for the record of the developer mode."""
    with suppress(OSError):
        said = dict(line.split("=", 1) for line in (root / "etc/os-release").read_text().splitlines() if "=" in line)
        return " ".join(said.get(name, "").strip('"') for name in ("NAME", "VERSION_ID", "BUILD_ID")).strip()
    return "?"


def _number(path: Path) -> int | None:
    with suppress(OSError, ValueError):
        return int(path.read_text())
    return None


def _duration(hours: float) -> str:
    minutes = round(hours * 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def battery(root: Path) -> dict:
    out = {}
    folder = next(iter(sorted((root / "sys/class/power_supply").glob("BAT*"))), None)
    if not folder:
        return out
    with suppress(OSError):
        out["percent"], out["state"] = _number(folder / "capacity"), (folder / "status").read_text().strip()
    current, volt, charge = (_number(folder / name) for name in ("current_now", "voltage_now", "charge_now"))
    if out.get("state") == "Discharging" and current and volt and charge:
        out["draw_watts"] = round(abs(current) * volt / 1e12, 1)
        out["remaining"] = _duration(charge / abs(current))
    elif out:
        out["remaining"] = "not running on battery"
    chargers = [_number(p) for p in (root / "sys/class/power_supply").glob("AC*/online")]
    if chargers:
        out["charger_connected"] = any(chargers)
        if any(chargers) and out.get("state") == "Not charging":
            out["state"] = "full enough: on the charger, held at the charge limit"
    return out


def temperature(root: Path) -> int | None:
    for hwmon in sorted((root / "sys/class/hwmon").glob("hwmon*")):
        with suppress(OSError):
            if (hwmon / "name").read_text().strip() == "k10temp" and (value := _number(hwmon / "temp1_input")):
                return round(value / 1000)
    return None


def properties(display: str = ":0") -> dict[str, int]:
    """Numbers gamescope publishes on its first X display."""
    names = ("GAMESCOPE_FOCUSED_APP", "GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK", "GAMESCOPE_FPS_LIMIT")
    with suppress(OSError, subprocess.SubprocessError):
        text = subprocess.run(["xprop", "-root", *names], env={**os.environ, "DISPLAY": display}, capture_output=True, text=True, timeout=2).stdout
        return {name: int(value) for name, value in re.findall(r"^(\w+)\(CARDINAL\) = (\d+)", text, re.M)}
    return {}


def shortcuts(data: bytes) -> dict[int, str]:
    """Non-Steam games from Steam's binary shortcuts.vdf: app id to name."""
    out = {}
    for entry in re.split(rb"\x00\d+\x00(?=\x02appid\x00)", data)[1:]:
        appid = struct.unpack_from("<I", entry, len(b"\x02appid\x00"))[0]
        if name := re.search(rb"\x01appname\x00([^\x00]*)\x00", entry, re.I):
            out[appid] = name[1].decode("utf-8", "replace")
    return out


def folders(home: Path) -> list[Path]:
    """Steam's library folders: the internal one first, then those on SD cards and other drives."""
    steam = home / ".local/share/Steam"
    found = [steam]
    with suppress(OSError):
        found += [Path(p) for p in re.findall(r'"path"\s+"([^"]+)"', (steam / "steamapps/libraryfolders.vdf").read_text())]
    return list({folder.resolve(): folder for folder in found if (folder / "steamapps").is_dir()}.values())


def manifests(folder: Path) -> list[dict[str, str]]:
    """What Steam notes about every game in a library folder. Its own tools, such as Proton, are left out."""
    out = []
    for file in sorted((folder / "steamapps").glob("appmanifest_*.acf")):
        with suppress(OSError):
            values = dict(reversed(re.findall(r'"(\w+)"\s+"([^"]*)"', file.read_text(errors="replace"))))     # the first of each name counts
            if values.get("appid", "").isdigit() and "name" in values and not NOT_GAMES.match(values["name"]):
                out.append(values)
    return out


def storage(home: Path | None = None, now: float | None = None, most: int = 8) -> dict:
    """Free space, the biggest games and those nobody has played for a year. Only reads Steam's notes, never the games' folders."""
    now, drives, games = time.time() if now is None else now, [], []
    for number, folder in enumerate(folders(home or Path.home())):
        drive = "internal storage" if not number else "SD card" if "mmcblk" in str(folder.resolve()) or "/run/media/" in str(folder) else str(folder)
        with suppress(OSError):
            disk = os.statvfs(folder)
            drives.append({"drive": drive, "free_gb": round(disk.f_bavail * disk.f_frsize / 1e9), "total_gb": round(disk.f_blocks * disk.f_frsize / 1e9)})
        for game in manifests(folder):
            size, played = int(game.get("SizeOnDisk") or 0), int(game.get("LastPlayed") or 0)
            games.append((size, played, {"name": game["name"].strip(), "gb": round(size / 1e9, 1), "drive": drive,
                                         "last_played": time.strftime("%Y-%m", time.localtime(played)) if played else "unknown"}))
    games.sort(key=lambda game: -game[0])
    idle = [game for game in games if game[1] < now - 365 * 86400]
    return {"drives": drives, "biggest_games": [game[2] for game in games[:most]],
            "not_played_for_a_year": {"games": len(idle), "gb": round(sum(game[0] for game in idle) / 1e9), "biggest": [game[2] for game in idle[:most]]}}


def library(home: Path) -> dict[int, str]:
    """Installed games: app id to name, Steam's and added ones."""
    steam = home / ".local/share/Steam"
    games = {int(game["appid"]): game["name"] for folder in folders(home) for game in manifests(folder)}
    for file in steam.glob("userdata/*/config/shortcuts.vdf"):
        with suppress(OSError):
            games |= shortcuts(file.read_bytes())
    return games


def playing_since(appid: int, root: Path) -> float | None:
    """Hours since Steam started this game."""
    with suppress(OSError, ValueError, StopIteration):
        uptime = float((root / "proc/uptime").read_text().split()[0])
        for process in (root / "proc").glob("[0-9]*"):
            with suppress(OSError):
                if f"AppId={appid}".encode() in (process / "cmdline").read_bytes().split(b"\0"):
                    ticks = int((process / "stat").read_text().rpartition(")")[2].split()[19])
                    return (uptime - ticks / os.sysconf("SC_CLK_TCK")) / 3600
    return None


def status(root: Path = Path("/"), home: Path | None = None, x: dict[str, int] | None = None) -> dict:
    home, x = home or Path.home(), properties() if x is None else x
    games = library(home)
    out: dict = {"source": "this Steam Deck", "time": time.strftime("%H:%M"), "battery": battery(root)}
    if (celsius := temperature(root)) is not None:
        out["temperature_celsius"] = celsius
    if refresh := x.get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"):
        out["display"] = {"refresh_hz": refresh, "frame_limit": x.get("GAMESCOPE_FPS_LIMIT") or "none"}
    with suppress(OSError):
        disk = os.statvfs(home)
        out["storage_free_gb"] = round(disk.f_bavail * disk.f_frsize / 1e9)
    appid = x.get("GAMESCOPE_FOCUSED_APP", 0)
    if appid in (0, STEAM_UI):
        out["running_game"] = None
    else:
        out["running_game"] = {"name": games.get(appid, "a game I cannot name")}
        if hours := playing_since(appid, root):
            out["running_game"]["session"] = _duration(hours)
    out["installed_games"] = sorted(set(games.values()), key=str.casefold)
    return out
