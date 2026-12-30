"""Why a game may not start: facts from Steam's own notes and logs on the Deck, and what to try first. Reads only."""
import os
import re
import time
from contextlib import suppress
from pathlib import Path

from . import hang, status

UPDATE_NEEDED, FILES_MISSING, FILES_CORRUPT, UPDATE_RUNNING, UPDATE_PAUSED, UPDATE_STARTED = 2, 32, 128, 256, 512, 1024
SHORT_S, GOOD_S, TAIL = 60, 60, 4_000_000

# A line of the log that may say why something ended. What healthy starts say as well is taken out afterwards.
TELLING = re.compile(r"(?i)error|fail|not found|cannot|can't|unable|exiting|abort|assert|exception|crash|missing|denied|no such|unsupported|"
                     r"invalid|out of memory|segfault|fatal|up to date|mismatch|incompatible")
STEAMS_OWN = re.compile(r"^\[\d+:\d+:|^(Adding|Removing) process|^reaping|^Game Recording|\.dmp\b|libMangoHud|^\[\d{4}-")
# In launch options somebody may have a server password or a key.
SECRET = re.compile(r"(?i)([\w+-]*(pass|pwd|token|secret|key|auth|login|user)\w*)([ =:]+)(\"[^\"]*\"|'[^']*'|[^\s%]+)")
PRIVATE = ((re.compile(r"/(home|run/media)/[^/\s]+(/[0-9a-f-]{36})?"), "~"), (re.compile(r"[\w.+-]+@[\w-]+\.\w+"), "…"), (re.compile(r"\b[A-Za-z0-9_-]{28,}\b"), "…"))

# What a line proves, and what it means. Only what was seen on a real Deck, with its reason, belongs here.
CAUSES = ((re.compile(r"lsfg-vk: .*error|Shader not found: \w+\[\d+\]", re.I),
           "the frame generation add-on lsfg-vk ended the game itself, because it does not fit the installed version of Lossless Scaling. The files of "
           "the game and Proton are not the reason. Simplest: leave the add-on out. To keep frame generation, all of this is needed: choose the branch "
           "lsfg-vk of Lossless Scaling in Steam, install LSFG-VK 0.15.0 or newer from its GitHub page (the Decky store may only have an old one, and "
           "installing that again does not help), then switch every game on again in the plugin"),)


# The same for a game that runs and does nothing: which add-ons were loaded together.
HANGS = ((frozenset({"frame generation (LSFG-VK)", "vkBasalt"}),
          "vkBasalt and LSFG-VK get in each other's way. Together they stop the game right at the start, and the screen stays black; the game itself is fine. The remedy: in the settings of "
          "the Decky plugin LSFG-VK, for this game, under Workarounds, switch 'Disable vkBasalt' on. Say it like that: use these names, and always say where the switch is"),)


def _tail(file: Path) -> str:
    with suppress(OSError), file.open("rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - TAIL))
        return f.read().decode("utf-8", "replace")
    return ""


def _when(stamp: str) -> float:
    return time.mktime(time.strptime(stamp, "%Y-%m-%d %H:%M:%S"))


def all_sessions(home: Path) -> dict[int, list[tuple[float, float | None]]]:
    """The last times every game ran: start and end. No end is noted while it runs, or if the Deck was switched off meanwhile. The first
    process of a start is the one with its command in quotes. A game added to Steam has a long number in one line of the log and a
    negative one in the other."""
    out: dict[int, list[tuple[float, float | None]]] = {}
    for stamp, started, ended in re.findall(r"^\[([\d :-]+)\] (?:AppID (\d+) adding PID \d+ as a tracked process \"|Remove (-?\d+) from running list)",
                                            _tail(home / ".local/share/Steam/logs/gameprocess_log.txt"), re.M):
        number = int(started or ended)
        appid = number >> 32 or number if number > 0 else number + (1 << 32)
        ran = out.setdefault(appid, [])
        if started:
            ran.append((_when(stamp), None))
        elif ran and ran[-1][1] is None:
            ran[-1] = ran[-1][0], _when(stamp)
    return out


def sessions(home: Path, appid: int) -> list[tuple[float, float | None]]:
    return all_sessions(home).get(appid, [])


def messages(home: Path, ran: list[tuple[float, float | None]], healthy: list[tuple[float, float]], most: int = 10) -> list[str]:
    """What Steam's log says around the last start and does not say around healthy ones. Paths of the user, addresses and keys are cut out."""
    if not ran:
        return []
    logs = home / ".local/share/Steam/logs"
    lines = [(_when(stamp), text.strip()) for name in ("console-linux.previous.txt", "console-linux.txt")
             for stamp, text in re.findall(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (.+)$", _tail(logs / name), re.M)]

    def around(start: float, end: float | None) -> list[str]:
        return [text for at, text in lines if start - 2 <= at <= (end or start + 30) + 2]

    def shape(text: str) -> str:
        return re.sub(r"\d+|0x[0-9a-f]+", "#", text)
    usual = {shape(text) for start, end in healthy[-5:] for text in around(start, min(end, start + 60))}
    out: list[str] = []
    for text in around(*ran[-1]):
        if TELLING.search(text) and not STEAMS_OWN.search(text) and shape(text) not in usual:
            for pattern, instead in PRIVATE:
                text = pattern.sub(instead, text)
            if text[:200] not in out:
                out.append(text[:200])
    return out[-most:]


def harmless(options: str) -> str:
    """Launch options as the model may see them. The user sees the real ones on the screen."""
    options = SECRET.sub(r"\1\3…", options)
    for pattern, instead in PRIVATE:
        options = pattern.sub(instead, options)
    return options[:200]


def launch_options(home: Path, appid: int) -> str:
    """What the user, or a plugin for them, has put in front of the game."""
    for file in (home / ".local/share/Steam/userdata").glob("*/config/localconfig.vdf"):
        with suppress(OSError):
            for block in re.finditer(rf'"{appid}"\s*\{{', text := file.read_text(errors="replace")):
                depth, at = 1, block.end()
                while depth and at < len(text):
                    if found := re.compile(r'"LaunchOptions"\s+"((?:\\.|[^"\\])*)"').match(text, at):
                        return re.sub(r"\\(.)", r"\1", found[1])
                    if quoted := re.compile(r'"(?:\\.|[^"\\])*"').match(text, at):
                        at = quoted.end()
                        continue
                    depth += {"{": 1, "}": -1}.get(text[at], 0)
                    at += 1
    return ""


def changed_since(home: Path, appid: int, good: float, options: str) -> list[dict]:
    """What Steam has updated since the game last ran properly: the game, Proton and its runtimes, and an add-on it is started with."""
    out = []
    for folder in status.folders(home):
        for file in sorted((folder / "steamapps").glob("appmanifest_*.acf")):
            with suppress(OSError, ValueError):
                values = dict(reversed(re.findall(r'"(\w+)"\s+"([^"]*)"', file.read_text(errors="replace"))))
                name, updated = values.get("name", ""), int(values.get("LastUpdated") or 0)
                matters = values.get("appid") == str(appid) or status.NOT_GAMES.match(name) or (name == "Lossless Scaling" and "lsfg" in options.lower())
                if matters and updated > good:
                    out.append({"name": name, "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(updated))})
    return out


def missing_starter(home: Path, options: str) -> str:
    """A program that the launch options start the game with, and that is not there: then nothing starts, and no log says why."""
    for word in options.partition("%command%")[0].split():
        word = word.strip("\"'")
        if word.startswith(("~/", "/")) and not Path(word.replace("~", str(home), 1) if word[0] == "~" else word).exists():
            return word
    return ""


def last_started(home: Path) -> int | None:
    """The game that was started last, for "it does not start" without a name."""
    found = re.findall(r"\] AppID (\d+) adding PID", _tail(home / ".local/share/Steam/logs/gameprocess_log.txt"))
    if not found:
        return None
    number = int(found[-1])
    return number >> 32 if number >> 32 else number


def compatibility_tool(home: Path, appid: int) -> dict:
    """Which Proton is used, and whether the user has chosen it."""
    steam = home / ".local/share/Steam"
    with suppress(OSError):
        config = (steam / "config/config.vdf").read_text(errors="replace")
        chosen = re.search(rf'"{appid}"\s*\{{\s*"name"\s*"([^"]+)"', config[config.find('"CompatToolMapping"'):])
        if chosen and '"CompatToolMapping"' in config:
            return {"tool": chosen[1], "chosen_by_user": True}
    noted = re.findall(rf'Mapping AppID {appid} to tool "([^"]*)" with priority (\d+)', _tail(steam / "logs/compat_log.txt"))
    return {"tool": noted[-1][0], "chosen_by_user": False} if noted and noted[-1][0] else {}


def facts(home: Path, appid: int, now: float | None = None, root: Path = Path("/"), watch=hang.watch) -> dict:
    now = time.time() if now is None else now
    out: dict = {"steam_game": appid < 1 << 31}
    for folder in status.folders(home):
        for game in status.manifests(folder):
            if game["appid"] == str(appid):
                flags = int(game.get("StateFlags") or 0)
                out["files"] = ("missing or damaged" if flags & (FILES_MISSING | FILES_CORRUPT) else
                                "being installed or updated now" if flags & (UPDATE_RUNNING | UPDATE_STARTED) else
                                "an update is paused" if flags & UPDATE_PAUSED else
                                "an update is waiting" if flags & UPDATE_NEEDED else "complete")
                with suppress(OSError):
                    disk = os.statvfs(folder)
                    out["free_gb_on_its_drive"] = round(disk.f_bavail * disk.f_frsize / 1e9)
    if tool := compatibility_tool(home, appid):
        out["compatibility"] = tool
    if options := launch_options(home, appid):
        out["launch_options"] = harmless(options)
        if starter := missing_starter(home, options):
            out["cause_found_in_the_log"] = (f"it is not the log but the launch options: they start the game with {harmless(starter)}, and that file is not there. So the game cannot start. The files of "
                                             "the game and Proton are not the reason. It is deleted when the plugin that made it is updated or removed. Simplest: remove the launch options. "
                                             "To keep the add-on: switch it on for this game again in its own plugin")
    everything = all_sessions(home)
    every = everything.get(appid, [])
    good = [(start, end) for start, end in every if end and end - start >= GOOD_S]
    ran = every[-5:]
    playing = bool(ran) and ran[-1][1] is None and status.playing_since(appid, root) is not None
    if ran:
        out["last_starts"] = [{"minutes_ago": round((now - start) / 60),
                               "ran": ("still running" if playing and start == ran[-1][0] else "unknown") if end is None else f"{round(end - start)} s" if end - start < 180 else f"{round((end - start) / 60)} min"}
                              for start, end in ran]
        out["last_start_ended_within_a_minute"] = short = ran[-1][1] is not None and ran[-1][1] - ran[-1][0] < SHORT_S
        if playing and (does := watch(appid, root)):
            out["what_it_does_right_now"] = does
            if does["state"].startswith("does nothing"):
                out["it_hangs"] = True
                if cause := next((meaning for together, meaning in HANGS if together <= set(does["add_ons_loaded"])), None):
                    out["cause_found_in_the_log"] = cause
        if short:
            healthy = [s for other in everything.values() for s in other if s[1] and s[1] - s[0] >= GOOD_S]
            out["log_of_the_last_start"] = messages(home, ran, sorted(healthy))
            if cause := next((meaning for pattern, meaning in CAUSES if any(pattern.search(line) for line in out["log_of_the_last_start"])), None):
                out["cause_found_in_the_log"] = cause
            if good:
                out["last_good_start"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(good[-1][0]))
                out["updated_since_then"] = changed_since(home, appid, good[-1][0], options)
    return out


def next_steps(facts: dict, others: dict) -> list[dict]:
    """What to do, the likeliest first. ``topic`` is an entry of the guide that shows and opens the place, ``tool`` something we can try."""
    files, compatibility = facts.get("files", ""), facts.get("compatibility", {})
    short, options, cause = facts.get("last_start_ended_within_a_minute"), facts.get("launch_options"), facts.get("cause_found_in_the_log")
    steps = []

    def step(why: str, **what) -> None:
        steps.append(what | {"why": why})
    if does := facts.get("what_it_does_right_now"):
        if facts.get("it_hangs"):
            step("it uses neither the processor nor the graphics chip; if that has gone on for a minute, it will not come back by itself. Close it", tool="stop_game")
            if cause and facts["steam_game"]:
                step("right after that: this opens the plugin and shows in the bubble where 'Disable vkBasalt' is", tool="decky_plugin", name="Decky LSFG-VK", remedy="disable_vkbasalt")
                step("only if they do not want to do it themselves: starts it once with vkBasalt switched off by a launch option of ours; if it runs, offer to keep it (the same call with "
                     "action remove). It replaces the launch options they have", tool="launch_options", action="try_without", remedy="disable_vkbasalt")
            elif options and facts["steam_game"]:
                step("after that, offer one start without the extra. If it runs, the user can leave it out for good", tool="launch_options", action="try_without")
            return steps + [{"topic": "game_compatibility_tool", "why": "if it hangs again without add-ons: another Proton version"}]
        if does["state"].startswith("works"):
            return [{"why": "it is busy, so wait some minutes first: the first start after an update can take long. Only if nothing has changed after that, close it (stop_game)"}]
        if does["state"].startswith("cannot be told"):
            return [{"why": "say honestly that you cannot see it. If the picture has not changed for a minute, offer to close it (stop_game); if it has only just started, wait half a minute first"}]
        if does["state"] == "paused":
            return [{"why": "Steam or a plugin has paused it; it goes on when that is taken back. Do not close it for that"}]
        return [{"why": "it draws pictures and is not frozen as a whole. Ask what exactly is stuck; perhaps it waits for an input, such as a button or a window"}]
    if options and facts["steam_game"] and (cause or short):
        step(f"it is started with the add-on '{options}'" + ("" if cause else ", and add-ons are a common reason") + "; one start without it proves it",
             tool="launch_options", action="try_without")
    if files and files != "complete" and "damaged" not in files:
        step(f"{files}; a game usually starts only after that", topic="current_downloads")
    if facts.get("free_gb_on_its_drive", 99) < 2:
        step("its drive is almost full", topic="storage_and_moving_games")
    if "unsupported" in others.get("valve_deck_test", {}).get("result", "") or others.get("protondb", {}).get("tier") == "borked":
        step("others could not get it to run on Linux or the Deck either; trying around may not help")
    if "damaged" in files:
        step("Steam itself says that files are missing or damaged", topic="game_check_files")
    if not cause:
        if compatibility.get("chosen_by_user"):
            step(f"the user has chosen {compatibility['tool']} by hand; the default may work better", topic="game_compatibility_tool")
        else:
            step("another Proton version, such as Proton Experimental, can help", topic="game_compatibility_tool")
        if short and facts["steam_game"] and "damaged" not in files:
            step("only if nothing else helped: nothing points to damaged files", topic="game_check_files")
    return steps
