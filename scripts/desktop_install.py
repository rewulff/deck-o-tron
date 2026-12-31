#!/usr/bin/env python3
"""Install, update or repair Deck-o-Tron from the desktop of a Steam Deck, for when Decky or its menu is no help. Started by the icon deck-o-tron.desktop.

Side effects: fetches the latest release from GitHub and compares its checksum. Puts the plugin into ~/homebrew/plugins/Deck-o-Tron. If it is there already, no password is needed: its
files belong to the user. The first time the folder has to be made by the administrator, so the password is asked for; whoever has none gets the ZIP in Downloads and is told what
to press in Decky. No password is ever set, kept or passed on. Settings, notes, keys and downloads stay. At the end it offers to restart the Deck.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from contextlib import suppress
from pathlib import Path

LATEST = "https://api.github.com/repos/rewulff/deck-o-tron/releases/latest"
NAME = "Deck-o-Tron"
TEXTS = {
    "de": {"no_decky": "Decky Loader fehlt noch. Installiere es zuerst, zum Beispiel über https://decky.xyz, und starte dieses Symbol dann noch einmal.",
           "ask_new": "Deck-o-Tron {version} installieren?\n\nDafür brauchst du einmal das Admin-Passwort dieses Decks.",
           "ask_again": "Deck-o-Tron {version} einspielen? Installiert ist {old}.\n\nDas repariert auch eine kaputte Installation. Einstellungen, Notizen und Schlüssel bleiben.",
           "password": "Admin-Passwort (sudo) dieses Decks", "wrong": "Das Passwort stimmt nicht.",
           "zip": "Auf diesem Deck ist kein Admin-Passwort gesetzt. Kein Problem: {file} liegt jetzt in Downloads.\n\nIm Gaming-Modus: Decky, Zahnrad, Allgemein, Entwicklermodus an. Dann Entwickler, "
                  "„Plugin aus ZIP-Datei installieren“.",
           "done": "Fertig, Deck-o-Tron {version} ist eingespielt. Das Deck muss einmal neu starten.\n\nJetzt neu starten?",
           "failed": "Das hat nicht geklappt, es wurde nichts verändert.\n\n{why}", "network": "GitHub ist nicht erreichbar.", "checksum": "Die Datei ist beschädigt angekommen. Versuch es noch einmal."},
    "en": {"no_decky": "Decky Loader is missing. Install it first, for example from https://decky.xyz, and start this icon again.",
           "ask_new": "Install Deck-o-Tron {version}?\n\nThis needs the administrator password of this Deck once.",
           "ask_again": "Put in Deck-o-Tron {version}? Installed is {old}.\n\nThis also repairs a broken installation. Settings, notes and keys stay.",
           "password": "Administrator (sudo) password of this Deck", "wrong": "The password is wrong.",
           "zip": "This Deck has no administrator password. No problem: {file} is in Downloads now.\n\nIn Gaming Mode: Decky, gear, General, switch on Developer mode. Then Developer, "
                  "“Install Plugin from ZIP File”.",
           "done": "Done, Deck-o-Tron {version} is in place. The Deck has to restart once.\n\nRestart now?",
           "failed": "That did not work, nothing was changed.\n\n{why}", "network": "GitHub cannot be reached.", "checksum": "The file has arrived damaged. Try again."}}


class Stop(Exception):
    """Something to tell the user, by the key of a text."""


def window(kind: str, text: str) -> tuple[bool, str]:
    """A small window of the desktop: whether OK was pressed, and what was typed."""
    done = subprocess.run(["zenity", f"--{kind}", "--title", NAME, "--width", "460", "--no-markup" if kind != "password" else "--modal", *(["--text", text] if kind != "password" else [])],
                          capture_output=True, text=True)
    return done.returncode == 0, done.stdout.strip("\n")


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as reply:
        return reply.read()


def latest(get=fetch) -> tuple[str, str, bytes]:
    """Version, file name and content of the newest release, compared with GitHub's checksum."""
    try:
        release = json.loads(get(LATEST))
        version = release["tag_name"].removeprefix("v")
        asset = next(a for a in release["assets"] if a["name"] == f"{NAME}-{version}.zip")
        content = get(asset["browser_download_url"])
    except (OSError, ValueError, KeyError, StopIteration):
        raise Stop("network") from None
    if asset.get("digest") != "sha256:" + hashlib.sha256(content).hexdigest():
        raise Stop("checksum")
    return version, asset["name"], content


def unpacked(content: bytes, folder: Path) -> Path:
    archive = folder / "plugin.zip"
    archive.write_bytes(content)
    with zipfile.ZipFile(archive) as packed:
        packed.extractall(folder)
    if not (folder / NAME / "plugin.json").is_file():
        raise Stop("checksum")
    return folder / NAME


def replace(new: Path, plugin: Path) -> None:
    """Every file that belongs to the user, each in one step. What only the administrator may write (plugin.json, new folders) stays as it is: it hardly ever changes."""
    for file in sorted(f for f in new.rglob("*") if f.is_file()):
        target = plugin / file.relative_to(new)
        if not target.parent.is_dir() or target.exists() and not os.access(target, os.W_OK):
            continue
        if os.access(target.parent, os.W_OK):
            part = target.with_name(target.name + ".new")
            shutil.copyfile(file, part)
            part.replace(target)
        elif target.exists():
            shutil.copyfile(file, target)


def renew_program(home: Path) -> None:
    """Have the plugin unpack the program again and look at every download; settings, notes and keys stand beside them and are not touched."""
    app = home / ".local/share/deck-o-tron/app"
    with suppress(OSError):
        subprocess.run(["systemctl", "--user", "stop", "deck-o-tron-body", "deck-o-tron-brain"], capture_output=True)
    if app.is_dir():
        (app / "VERSION").write_text("repair")
        (app / "runtime/ready").unlink(missing_ok=True)


def as_administrator(new: Path, plugin: Path, password: str) -> bool:
    """Make the folder as Decky does: it and plugin.json belong to root, the rest to the user."""
    user = f"{os.getuid()}:{os.getgid()}"
    script = 'set -e; cp -r "$1" "$2"; chown -R "$3" "$2"; chown root:root "$2" "$2/plugin.json"; chmod -R u=rwX,go=rX "$2"'
    return subprocess.run(["sudo", "-S", "-k", "-p", "", "sh", "-c", script, "sh", str(new), str(plugin), user], input=password + "\n", text=True, capture_output=True).returncode == 0


def has_password() -> bool:
    with suppress(OSError):
        said = subprocess.run(["passwd", "-S"], capture_output=True, text=True).stdout.split()
        return len(said) > 1 and said[1] != "NP"
    return False


def main(home: Path = Path.home(), ask=window, get=fetch) -> int:
    texts = TEXTS["de" if os.environ.get("LANG", "").startswith("de") else "en"]
    plugins = home / "homebrew/plugins"
    plugin = plugins / NAME
    if not plugins.is_dir():
        ask("info", texts["no_decky"])
        return 1
    try:
        version, name, content = latest(get)
        with tempfile.TemporaryDirectory(prefix="deck-o-tron-") as folder:
            new = unpacked(content, Path(folder))
            if os.access(plugin / "main.py", os.W_OK):
                old = "?"
                with suppress(OSError, ValueError, KeyError):
                    old = json.loads((plugin / "package.json").read_text())["version"]
                if not ask("question", texts["ask_again"].format(version=version, old=old))[0]:
                    return 0
                replace(new, plugin)
            elif not has_password():
                (home / "Downloads").mkdir(exist_ok=True)
                (home / "Downloads" / name).write_bytes(content)
                ask("info", texts["zip"].format(file=name))
                return 0
            else:
                if not ask("question", texts["ask_new"].format(version=version))[0]:
                    return 0
                while True:
                    typed, password = ask("password", texts["password"])
                    if not typed:
                        return 0
                    if as_administrator(new, plugin, password):
                        break
                    ask("error", texts["wrong"])
        renew_program(home)
    except (Stop, OSError, zipfile.BadZipFile) as why:
        ask("error", texts["failed"].format(why=texts.get(str(why), str(why))))
        return 1
    if ask("question", texts["done"].format(version=version))[0]:
        subprocess.run(["systemctl", "reboot"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
