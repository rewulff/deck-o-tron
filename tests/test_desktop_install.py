"""The icon on the desktop: it repairs without a password, keeps what belongs to the user, and changes nothing if something is wrong."""
import hashlib
import importlib.util
import io
import json
import os
import zipfile
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("desktop_install", Path(__file__).resolve().parent.parent / "scripts/desktop_install.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


def packed(version="9.0.0", **more):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in {"plugin.json": "new", "main.py": "new", "package.json": json.dumps({"version": version}), "dist/index.js": "new", "dist/app.zip": "new", **more}.items():
            archive.writestr(f"Deck-o-Tron/{name}", text)
    return out.getvalue()


def github(content, digest=None, version="9.0.0"):
    asset = {"name": f"Deck-o-Tron-{version}.zip", "browser_download_url": "zip", "digest": "sha256:" + (digest or hashlib.sha256(content).hexdigest())}
    return lambda url: content if url == "zip" else json.dumps({"tag_name": f"v{version}", "assets": [asset]}).encode()


@pytest.fixture
def deck(tmp_path, monkeypatch):
    ran, said = [], []
    monkeypatch.setattr(d.subprocess, "run", lambda command, **_: ran.append(command))
    plugin, app = tmp_path / "homebrew/plugins/Deck-o-Tron", tmp_path / ".local/share/deck-o-tron/app"
    (plugin / "dist").mkdir(parents=True), (app / "runtime").mkdir(parents=True)
    for name in ("plugin.json", "main.py", "dist/index.js"):
        (plugin / name).write_text("old")
    (plugin / "package.json").write_text("broken {")
    (app / "VERSION").write_text("0.12.0 abc"), (app / "runtime/ready").write_text("python3.14"), (app / "runtime/notes.json").write_text("mine")

    def answers(*given):
        given = list(given)

        def ask(kind, text):
            said.append((kind, text))
            return given.pop(0) if given else (False, "")
        return ask
    return tmp_path, plugin, app, answers, said, ran


def test_it_repairs_what_is_there_without_a_password(deck):
    home, plugin, app, answers, said, ran = deck
    (plugin / "plugin.json").chmod(0o444)
    assert d.main(home, answers((True, ""), (True, "")), github(packed())) == 0
    assert (plugin / "main.py").read_text() == (plugin / "dist/index.js").read_text() == (plugin / "dist/app.zip").read_text() == "new" and (plugin / "plugin.json").read_text() == "old"
    assert (app / "VERSION").read_text() == "repair" and not (app / "runtime/ready").exists() and (app / "runtime/notes.json").read_text() == "mine"
    assert not any("sudo" in command for command in ran) and ran[-1] == ["systemctl", "reboot"] and [kind for kind, _ in said] == ["question", "question"]
    assert not list(plugin.rglob("*.new"))


@pytest.mark.parametrize("get,answer", [(github(packed(), digest="0" * 64), []), (github(b"no zip"), []), (github(packed()), [(False, "")])])
def test_if_something_is_wrong_or_the_user_says_no_nothing_changes(deck, get, answer):
    home, plugin, app, answers, said, ran = deck
    d.main(home, answers(*answer), get)
    assert (plugin / "main.py").read_text() == "old" and (app / "VERSION").read_text() == "0.12.0 abc" and not ran


def test_no_network_is_said_in_words(deck):
    home, _, _, answers, said, _ = deck

    def offline(url):
        raise OSError
    assert d.main(home, answers(), offline) == 1 and "GitHub" in said[0][1]


def test_without_decky_or_without_a_password_it_says_what_to_do(deck, monkeypatch, tmp_path):
    home, plugin, _, answers, said, ran = deck
    assert d.main(tmp_path / "nobody", answers(), github(packed())) == 1 and "decky.xyz" in said[-1][1]
    plugin.rename(plugin.with_name("gone"))
    monkeypatch.setattr(d, "has_password", lambda: False)
    assert d.main(home, answers(), github(packed())) == 0
    assert (home / "Downloads/Deck-o-Tron-9.0.0.zip").read_bytes() == packed() or "Downloads" in said[-1][1]
    assert not ran and not plugin.exists()


def test_the_first_time_the_password_is_asked_for_until_it_is_right(deck, monkeypatch):
    home, plugin, _, answers, said, ran = deck
    plugin.rename(plugin.with_name("gone"))
    tried = []
    monkeypatch.setattr(d, "has_password", lambda: True)
    monkeypatch.setattr(d, "as_administrator", lambda new, there, password: tried.append(password) or password == "richtig")
    assert d.main(home, answers((True, ""), (True, "falsch"), (True, ""), (True, "richtig"), (False, "")), github(packed())) == 0
    assert tried == ["falsch", "richtig"] and "falsch" not in str(ran) + str(said) and ["systemctl", "reboot"] not in ran


def test_both_languages_have_the_same_texts():
    assert set(d.TEXTS["de"]) == set(d.TEXTS["en"]) and os.path.exists(Path(__file__).resolve().parent.parent / "scripts/deck-o-tron.desktop")
