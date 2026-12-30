"""Downloads that are not part of this project: models, voices, and the speech program Piper.

Piper contains espeak-ng and is licensed under GPL-3.0-or-later. It is neither a dependency nor bundled: the user fetches it
with `deck-o-tron setup`, unchanged from PyPI, with its licence texts. Everything here is pinned by version and SHA-256.
"""
import hashlib
import http.client
import json
import os
import platform
import shutil
import sys
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

EARS = "parakeet-ultra-Q8_0.gguf"
PIPER = "piper"
_EARS_REPO = "https://huggingface.co/handy-computer/parakeet-ultra-gguf/resolve/39eeb55181f0d354fd934f06e92fd8d5037fed8e/"
_VOICES_REPO = "https://huggingface.co/rhasspy/piper-voices/resolve/b35e8d70c72a6e090b48d2886a80bce91d8a9593/"
_PYPI = "https://files.pythonhosted.org/packages/"
_PIPER_NOTE = "Piper 1.9.2, GPL-3.0-or-later, source: https://github.com/OHF-voice/piper1-gpl/tree/v1.9.2"
_PIPER_WHEELS = {
    ("linux", "x86_64"): ("3d/45/fc821cfc3d380a754f7056aebbaf89d3b836130466842d29870e347c8dd3/"
                          "piper_tts-1.9.2-cp39-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.manylinux_2_28_x86_64.whl",
                          "d6a62533362dc536efba5a71723a53c12676466904bea0ffe0d9e731b2e212a5"),
    ("darwin", "arm64"): ("f7/ba/7fb6260d4ec651c83ed95790ee8e1315d71db6293abde0ddadea00be6448/piper_tts-1.9.2-cp39-abi3-macosx_11_0_arm64.whl",
                          "447eb299213b9629ca89f453934ae73f7044693332ac7e3a353a4207974d5b55"),
}


@dataclass(frozen=True)
class Download:
    target: str             # below the runtime folder
    url: str
    sha256: str
    unpack: bool = False    # a zip or wheel that becomes the folder ``target``
    note: str = ""
    size: int = 0           # bytes, for the progress

    def stamp(self, runtime: Path) -> Path:
        return runtime / self.target / ".sha256"

    def present(self, runtime: Path, thorough: bool = False) -> bool:
        path = runtime / self.target
        if self.unpack:
            return self.stamp(runtime).is_file() and self.stamp(runtime).read_text() == self.sha256
        return path.is_file() and (not thorough or _sha256(path) == self.sha256)


def downloads(system: str = sys.platform, machine: str = platform.machine()) -> list[Download]:
    if (system, machine) not in _PIPER_WHEELS:
        sys.exit(f"Piper is set up for {', '.join('/'.join(k) for k in _PIPER_WHEELS)}, not for {system}/{machine}")
    path, checksum = _PIPER_WHEELS[system, machine]
    voices = _VOICES_REPO
    return [
        Download("models/" + EARS, _EARS_REPO + EARS, "007a59761e9258779f189df396b50d12b83bb5b79e66df4b955c230d2f2a0a59",
                 note="Parakeet Ultra by moondream, GGUF by handy-computer, CC-BY-4.0", size=740_363_168),
        Download("voices/de_DE-thorsten-medium.onnx", voices + "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx",
                 "fd270eb3d1ebf91d763f8a0f949b1b1bebdfefaea18c3aaf8577dd34536e064f", note="Thorsten-Voice, dataset CC0", size=63_221_984),
        Download("voices/de_DE-thorsten-medium.onnx.json", voices + "de/de_DE/thorsten/medium/de_DE-thorsten-medium.onnx.json",
                 "e5bb7410dcbbcc0be6f4544f6bc66612b315ab5cb3099ec44bb46d860bc7cca9"),
        Download("voices/en_US-joe-medium.onnx", voices + "en/en_US/joe/medium/en_US-joe-medium.onnx",
                 "abf4b998e34045cbd00eaf050de2de620f81ded6eb8b85a24b022a1c2b3f08d2", note="Joe, dataset CC0", size=63_221_984),
        Download("voices/en_US-joe-medium.onnx.json", voices + "en/en_US/joe/medium/en_US-joe-medium.onnx.json",
                 "9b91a652090ffa8a49e36569afa9acc8ead2b3a22a950e8e6ca11914f3e85d56"),
        Download(PIPER, _PYPI + path, checksum, unpack=True, note=_PIPER_NOTE, size=34_809_967),
    ]


def missing(runtime: Path, items: list[Download]) -> list[Download]:
    return [d for d in items if not d.present(runtime)]


def wheels(minor: int = sys.version_info[1]) -> list[Download]:
    """The Python packages, on a Deck that has neither pip nor uv. Written by scripts/wheels.py from uv.lock."""
    known = json.loads(Path(__file__).with_name("wheels.json").read_text())
    if f"3.{minor}" not in known:
        sys.exit(f"This SteamOS has Python 3.{minor}, and this version of Deck-o-Tron knows only {', '.join(known)}. Please update the plugin.")
    return [Download(f"python/cp3{minor}/{w['name']}", w["url"], w["sha256"], unpack=True, size=w["size"]) for w in known[f"3.{minor}"]]


def everything() -> list[Download]:
    """What this installation needs. On a Deck the start script sets DECKOTRON_APP; elsewhere uv takes care of the packages."""
    return (wheels() if os.environ.get("DECKOTRON_APP") else []) + downloads()


def mark_ready(runtime: Path) -> None:
    """For the start script, which has to answer quickly: complete, for this Python. A new SteamOS may bring another one."""
    (runtime / "ready").write_text(Path(sys.executable).resolve().name)


def printed(event: str, **more) -> None:
    if event == "part" and not more["done"]:
        print(f"loading  {more['name']}" + (f"  ({more['note']})" if more["note"] else ""), flush=True)
    if event == "failed":
        print(more["text"], file=sys.stderr)


def as_json(event: str, **more) -> None:
    print(json.dumps({"event": event, **more}), flush=True)


def setup(runtime: Path, items: list[Download], tell: Callable = printed) -> int:
    """Fetch what is not there. Nothing with a wrong checksum is installed, and an interrupted setup goes on where it was.

    ``tell("part", name, note, done, all)`` counts bytes over everything that has to be loaded; ``tell("failed", text)`` ends it."""
    wanted = [d for d in items if not d.present(runtime, thorough=True)]
    total, before = sum(d.size for d in wanted), 0
    runtime.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(runtime).free < total * 1.5 + 200_000_000 * bool(total):
        tell("failed", text=f"Not enough space: {total * 1.5 / 1e9 + 0.2:.1f} GB are needed on the internal storage.", reason="space")
        return 1
    for d in wanted:
        target = runtime / d.target
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        try:
            for done in _load(d.url, part):
                tell("part", name=d.target, note=d.note, done=before + min(done, d.size or done), all=total)
        except (OSError, http.client.HTTPException) as exc:
            tell("failed", text=f"{d.target} could not be loaded: {exc}", reason="network")
            return 1
        before += d.size
        if _sha256(part) != d.sha256:
            tell("failed", text=f"checksum mismatch, not installed: {part}", reason="checksum")
            part.unlink()           # or the next try would go on with it
            return 1
        if d.unpack:
            fresh = target.with_name(target.name + ".new")
            shutil.rmtree(fresh, ignore_errors=True)
            with zipfile.ZipFile(part) as archive:
                archive.extractall(fresh)
            (fresh / ".sha256").write_text(d.sha256)
            shutil.rmtree(target, ignore_errors=True)
            fresh.rename(target)
            part.unlink()
        else:
            part.replace(target)
    if os.environ.get("DECKOTRON_APP"):
        for old in (runtime / "python").glob("cp*"):
            if old.name != f"cp3{sys.version_info[1]}":
                shutil.rmtree(old, ignore_errors=True)
        mark_ready(runtime)
    return 0


def _load(url: str, file: Path) -> Iterator[int]:
    """Bytes so far, every few megabytes. Goes on with a part that is there already, if the server can do that; the checksum decides in the end."""
    done = file.stat().st_size if file.exists() else 0
    yield done
    try:
        source = urllib.request.urlopen(urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {}), timeout=60)
    except urllib.error.HTTPError as exc:
        if not done or exc.code != 416:         # 416: there is nothing after this part, so it is complete or wrong
            raise
        return
    if getattr(source, "status", 200) != 206:
        done = 0
    with source, file.open("ab" if done else "wb") as out:
        while block := source.read(8 << 20):
            out.write(block)
            done += len(block)
            yield done


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()
