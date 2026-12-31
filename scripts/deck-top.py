#!/usr/bin/env python3
"""What the Deck is doing right now, drawn in this terminal: processor, graphics, memory, temperature, power, and who uses them.

    scripts/deck-top.py                 # live, Ctrl+C ends it
    scripts/deck-top.py --self-test     # three samples as text, exit code 1 when a value is missing
    scripts/deck-top.py other-host      # another target

Runs on the development machine. Side effects on the Deck: none on disk. It opens one SSH connection and starts one Python process there
that only reads /proc and /sys once a second and ends with the connection. The graphics use per process is a mean of four
seconds and covers the processes of the login user only.
"""

import argparse
import json
import shutil
import subprocess
import sys
from collections import deque

SAMPLER = r'''# deck-top
import glob, json, os, time

def read(path, default=""):
    try:
        with open(path) as file: return file.read()
    except OSError: return default

def number(path):
    text = read(path).strip()
    return int(text) if text.lstrip("-").isdigit() else None

card = next((os.path.dirname(p) for p in glob.glob("/sys/class/drm/card[0-9]*/device/gpu_busy_percent")), "")
sensors = {read(p).strip(): os.path.dirname(p) for p in glob.glob("/sys/class/hwmon/hwmon*/name")}
gpu, battery, tick = sensors.get("amdgpu", ""), next(iter(glob.glob("/sys/class/power_supply/BAT*")), ""), os.sysconf("SC_CLK_TCK")

def cores():
    return [[int(x) for x in line.split()[1:9]] for line in read("/proc/stat").splitlines() if line.startswith("cpu")]

def processes():
    found = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        head, _, rest = read(f"/proc/{pid}/stat").rpartition(")")
        if not rest: continue
        fields, clients = rest.split(), {}
        try: links = [fd for fd in os.scandir(f"/proc/{pid}/fd") if os.readlink(fd.path).startswith("/dev/dri/")]
        except OSError: links = []
        for fd in links:
            info = dict(line.split(":", 1) for line in read(f"/proc/{pid}/fdinfo/{fd.name}").splitlines() if ":" in line)
            clients[info.get("drm-client-id", fd.name)] = sum(int(v.split()[0]) for k, v in info.items()
                                                              if k in ("drm-engine-gfx", "drm-engine-compute"))
        command = read(f"/proc/{pid}/cmdline").replace("\0", " ").strip()
        found[pid] = (head.partition("(")[2], command, int(fields[11]) + int(fields[12]), int(fields[21]) * os.sysconf("SC_PAGE_SIZE"), clients)
    return found

# The driver's counter per process jumps and even runs backwards for a moment (seen on 2026-12-31): only the mean of some seconds is of use.
before, then, at, kept = cores(), processes(), time.monotonic(), []
while True:
    time.sleep(1)
    busy = [number(card + "/gpu_busy_percent")] if card else []
    now, who, moment = cores(), processes(), time.monotonic()
    past, load = moment - at, []
    kept = [*kept, (at, then)][-4:]
    for a, b in zip(before, now):
        spent = [y - x for x, y in zip(a, b)]
        load.append(round(100 * (1 - (spent[3] + spent[4]) / max(1, sum(spent)))))
    memory = {k: int(v.split()[0]) // 1024 for k, _, v in (l.partition(":") for l in read("/proc/meminfo").splitlines())}
    shown = []
    for pid, (name, command, ticks, resident, clients) in who.items():
        if pid not in then or then[pid][0] != name: continue
        cpu = 100 * (ticks - then[pid][2]) / tick / past
        since, old = next((when, seen[pid][4]) for when, seen in kept if pid in seen and seen[pid][0] == name)
        graphics = min(100, max(0, sum(ns - old.get(c, ns) for c, ns in clients.items()) / (moment - since) / 1e7))
        shown.append([int(pid), name, command[:160], round(cpu), round(graphics), resident >> 20])
    ram, vram = memory["MemTotal"] - memory["MemAvailable"], [number(f"{card}/mem_info_{k}") for k in ("vram_used", "gtt_used")]
    print(json.dumps({"cpu": load[0], "cores": load[1:], "gpu": busy[0] if busy else None, "ram": ram, "ram_total": memory["MemTotal"],
        "swap": memory["SwapTotal"] - memory["SwapFree"], "gpu_memory": sum(vram) >> 20 if None not in vram else None,
        "clock": (number(gpu + "/freq1_input") or 0) // 10**6 or None, "temperature": (number(gpu + "/temp1_input") or 0) // 1000 or None,
        "watts": round((number(gpu + "/power1_average") or number(gpu + "/power1_input") or 0) / 1e6, 1) or None,
        "battery": number(battery + "/capacity"), "charging": read(battery + "/status").strip(),
        "processes": sorted(shown, key=lambda p: -(p[3] / 8 + p[4]))[:8]}), flush=True)
    before, then, at = now, who, moment
'''

BLOCKS, PLAIN, GREY = " ▁▂▃▄▅▆▇█", "\x1b[0m", "\x1b[90m"
NEEDED = ("cpu", "gpu", "ram", "ram_total", "gpu_memory", "clock", "temperature", "watts", "battery")


def graph(values: list[float], width: int, height: int) -> list[str]:
    """Percentages as columns, newest on the right. The first line is the top one."""
    shown = [min(100.0, max(0.0, value)) for value in values[-width:]]
    lines = []
    for row in reversed(range(height)):
        cells = [round(value / 100 * height * 8) - row * 8 for value in shown]
        lines.append(" " * (width - len(shown)) + "".join(BLOCKS[min(8, max(0, cell))] for cell in cells))
    return lines


def colour(percent: float) -> str:
    return "\x1b[31m" if percent >= 90 else "\x1b[33m" if percent >= 60 else "\x1b[32m"


def what(name: str, command: str) -> str:
    """A name one recognises: 'python3' and 'main' say nothing, their first arguments do."""
    if "# deck-top" in command:
        return "deck-top (this monitor)"
    words = command.split()
    if name.startswith(("python", "main", "sh", "bash", "wine", "GameThread", "MainThrd")) and len(words) > 1:
        return " ".join([words[0].rpartition("/")[2], *words[1:]])
    return name


def screen(sample: dict, history: dict, width: int, lines: int) -> str:
    """One whole picture as text with colours."""
    def show(value, unit: str) -> str:
        return "-" if value is None else f"{value}{unit}"

    height = max(2, min(8, (lines - 14) // 3))
    ram = f"{sample['ram'] / 1024:.1f} of {sample['ram_total'] / 1024:.1f} GB, swap {sample['swap'] / 1024:.1f} GB"
    titles = {"cpu": f"CPU {sample['cpu']} %   busiest core {max(sample['cores'], default=0)} %",
              "gpu": f"GPU {show(sample['gpu'], ' %')}   {show(sample['clock'], ' MHz')}   {show(sample['temperature'], ' °C')}   "
                     f"{show(sample['watts'], ' W')}   holds {show(sample['gpu_memory'], ' MB')}",
              "ram": f"RAM {ram}   battery {show(sample['battery'], ' %')} {sample['charging'].lower()}"}
    out = []
    for key, title in titles.items():
        last = history[key][-1] if history[key] else 0
        out += [title[:width], *(f"{colour(last)}{line}{PLAIN}" for line in graph(list(history[key]), width, height))]
    header = f"{'CPU %':>6}{'GPU %':>7}{'MB':>7}  process   (100 % CPU = one core of 8, GPU as mean of 4 s)"
    out.append(f"{GREY}{header[:width]}{PLAIN}")
    for _, name, command, cpu, gpu, resident in sample["processes"]:
        out.append(f"{cpu:>6}{gpu:>7}{resident:>7}  {what(name, command)}"[:width])
    return "\n".join(out[:lines - 1])


def missing(sample: dict) -> list[str]:
    return [key for key in NEEDED if sample.get(key) is None]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("target", nargs="?", default="steamdeck", help="SSH name of the Deck")
    parser.add_argument("--self-test", action="store_true", help="three samples as text, read-only like everything here")
    options = parser.parse_args()
    # The process there ends at its next line once the connection is gone.
    quoted = "'" + SAMPLER.replace("'", "'\"'\"'") + "'"
    remote = subprocess.Popen(["ssh", "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=5", options.target, f"exec nice -n 5 python3 -uIc {quoted}"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    history = {key: deque(maxlen=600) for key in ("cpu", "gpu", "ram")}
    count = 0
    try:
        for line in remote.stdout:
            sample, count = json.loads(line), count + 1
            if options.self_test:
                print({key: value for key, value in sample.items() if key != "processes"}, *sample["processes"][:3], sep="\n  ")
                if missing(sample):
                    print("missing:", ", ".join(missing(sample)))
                    return 1
                if count == 3:
                    return 0
                continue
            history["cpu"].append(sample["cpu"])
            history["gpu"].append(sample["gpu"] or 0)
            history["ram"].append(100 * sample["ram"] / sample["ram_total"])
            size = shutil.get_terminal_size()
            sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[H\x1b[2J" + screen(sample, history, size.columns, size.lines))
            sys.stdout.flush()
    except KeyboardInterrupt:
        return 0
    finally:
        remote.terminate()
        if not options.self_test:
            print(PLAIN + "\x1b[?25h\x1b[?1049l", end="")
    print(f"No connection to {options.target}, or it ended. Is the Deck awake and SSH on?", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
