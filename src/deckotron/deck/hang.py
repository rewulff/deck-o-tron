"""Whether a running game still does something: a hanging one ends no log, so it has to be watched. Reads /proc only, for a few seconds.

Steam starts every game below a process of its own, which keeps all of the game's processes under it. For these: time on the processor, time on the
graphics chip (the amdgpu driver notes it for every client), and which Vulkan add-ons are loaded.
Self-test on a Deck while a game runs:  python3 -m deckotron.deck.hang [APPID]
"""
import json
import os
import re
import sys
import time
from contextlib import suppress
from pathlib import Path

from . import status

WATCH_S = 4
# Per second. Measured on 2026-12-30 with two games: drawing 197 to 547 ms of graphics; hanging 0.0, with 28 to 38 ms on the processor; starting 122 ms and more.
DRAWS_MS, WORKS_MS = 2, 80
YOUNG_S = 15            # a healthy game had begun to draw 13 s after its start
LAYERS = {"lsfg-vk": "frame generation (LSFG-VK)", "vkbasalt": "vkBasalt", "mangohud": "MangoHud", "optiscaler": "OptiScaler", "reshade": "ReShade"}


def processes(appid: int, root: Path = Path("/")) -> list[int]:
    """Steam's process for this game and everything below it."""
    parents, top = {}, []
    for folder in (root / "proc").glob("[0-9]*"):
        with suppress(OSError, ValueError, IndexError):
            pid = int(folder.name)
            parents[pid] = int((folder / "stat").read_text().rpartition(")")[2].split()[1])
            if f"AppId={appid}".encode() in (folder / "cmdline").read_bytes().split(b"\0"):
                top.append(pid)
    out = list(top)
    for pid in out:                     # grows while we go through it
        out += [child for child, parent in parents.items() if parent == pid and child not in out]
    return out


def _used(pids: list[int], root: Path) -> tuple[dict[int, float], dict[str, float], int]:
    """Milliseconds on the processor by process, on the graphics chip by client, and how many processes are stopped."""
    cpu, gfx, stopped = {}, {}, 0
    for pid in pids:
        folder = root / "proc" / str(pid)
        with suppress(OSError, ValueError, IndexError):
            fields = (folder / "stat").read_text().rpartition(")")[2].split()
            cpu[pid] = (int(fields[11]) + int(fields[12])) * 1000 / os.sysconf("SC_CLK_TCK")
            stopped += fields[0] in "Tt"
        with suppress(OSError):
            for file in (folder / "fdinfo").iterdir():
                with suppress(OSError):
                    text = file.read_text()
                    if client := re.search(r"^drm-client-id:\s*(\d+)", text, re.M):         # the same client may be open several times
                        gfx[client[1]] = sum(int(ns) for ns in re.findall(r"^drm-engine-(?:gfx|compute):\s*(\d+) ns", text, re.M)) / 1e6
    return cpu, gfx, stopped


def running(library: dict[int, str], root: Path = Path("/")) -> dict[int, str]:
    """Games that Steam has started and that are still there, also one that has never shown a picture: Steam itself does not call that one running."""
    out = {}
    for folder in (root / "proc").glob("[0-9]*"):
        with suppress(OSError):
            for part in (folder / "cmdline").read_bytes().split(b"\0"):
                if found := re.fullmatch(rb"AppId=(\d+)", part):
                    out[int(found[1])] = library.get(int(found[1]), "the game")
    return out


def layers(pids: list[int], root: Path = Path("/")) -> list[str]:
    """Add-ons that sit between the game and the graphics chip."""
    found = set()
    for pid in pids:
        with suppress(OSError):
            text = (root / "proc" / str(pid) / "maps").read_text(errors="replace").casefold()
            found |= {name for mark, name in LAYERS.items() if re.search(rf"/[^/\n]*{mark}[^/\n]*\.(so|dll)", text)}
    return sorted(found)


def watch(appid: int, root: Path = Path("/"), seconds: float = WATCH_S, sleep=time.sleep) -> dict:
    """What the game does now. Empty if it does not run or nothing could be read."""
    pids = processes(appid, root)
    before = _used(pids, root)
    sleep(seconds)
    after = _used(pids, root)
    if not after[0]:
        return {}

    def spent(which: int) -> float:
        return sum(max(0, value - before[which].get(key, value)) for key, value in after[which].items()) / seconds
    cpu, gfx = spent(0), spent(1)
    # Without any client of the graphics chip it may only be too early, or not readable: then nothing is said about drawing.
    age = status.playing_since(appid, root)
    if gfx < DRAWS_MS and cpu < WORKS_MS and not after[2]:
        if appid >= 1 << 31:        # through another launcher: only that is below Steam's process (seen with Heroic, whose game ran well)
            return {"state": "cannot be told: it was started through another launcher, so only that can be seen"}
        if age is not None and age * 3600 < YOUNG_S:
            return {"state": "cannot be told yet: it was started only some seconds ago"}
    state = ("paused" if after[2] and after[2] >= len(after[0]) - 1 else "draws pictures, so it is not frozen as a whole" if gfx >= DRAWS_MS else
             "works, but draws nothing: loading, preparing shaders, or stuck" if cpu >= WORKS_MS else "does nothing at all: it hangs, or waits for something")
    return {"state": state, "processor_ms_per_second": round(cpu), "graphics_ms_per_second": round(gfx, 1), "uses_graphics_chip": bool(after[1]),
            "add_ons_loaded": layers(pids, root)}


def main() -> int:
    appid = int(sys.argv[1]) if len(sys.argv) > 1 else status.properties().get("GAMESCOPE_FOCUSED_APP", 0)
    print(json.dumps({"appid": appid, "processes": len(processes(appid)), **watch(appid)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
