#!/usr/bin/env python3
"""Write src/deckotron/wheels.json: the Python packages a Steam Deck fetches at setup, taken from uv.lock.

Usage: uv run python scripts/wheels.py      (after every change of uv.lock; a test compares both)
Needs no network: the lock file already has address, SHA-256 and size of every file. SteamOS has no pip, so setup unpacks them itself.
"""
import json
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "src/deckotron/wheels.json"
PYTHONS = (13, 14)          # 3.x on SteamOS; add the next one before SteamOS brings it


def fitting(url: str, minor: int) -> int:
    """How well a wheel fits, 0 for not at all."""
    python, abi, system = url.removesuffix(".whl").rsplit("/", 1)[1].split("-")[-3:]
    if not (system == "any" or ("x86_64" in system and "manylinux" in system)):
        return 0
    if (python, abi) == (f"cp3{minor}", f"cp3{minor}"):
        return 3
    if abi == "abi3" and int(re.fullmatch(r"cp3(\d+)", python.split(".")[0])[1]) <= minor:
        return 2
    return 1 if abi == "none" and "py3" in python.split(".") else 0


def collect() -> dict[str, list[dict]]:
    wanted = subprocess.run(["uv", "export", "-q", "--no-dev", "--no-emit-project", "--no-hashes", "--no-annotate", "--no-header"],
                            cwd=ROOT, capture_output=True, text=True, check=True).stdout
    names = [line.split("==")[0].strip() for line in wanted.splitlines() if "==" in line and "sys_platform == 'win32'" not in line]
    packages = {p["name"]: p for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    out = {}
    for minor in PYTHONS:
        out[f"3.{minor}"] = []
        for name in names:
            best = max(packages[name]["wheels"], key=lambda wheel: fitting(wheel["url"], minor))
            if not fitting(best["url"], minor):
                raise SystemExit(f"{name} has no wheel for Python 3.{minor} on a Steam Deck")
            out[f"3.{minor}"].append({"name": name, "url": best["url"], "sha256": best["hash"].removeprefix("sha256:"), "size": best["size"]})
    return out


if __name__ == "__main__":
    FILE.write_text(json.dumps(collect(), indent=1) + "\n")
    print(f"wrote {FILE}")
