"""What `deck-o-tron setup` fetches. Downloads come from local files."""
import hashlib
import json
import subprocess
import sys
import tomllib
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from deckotron import setup as s

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def shop(tmp_path):
    """A model file and a small package, as a server would offer them."""
    (tmp_path / "model.bin").write_bytes(b"model")
    with zipfile.ZipFile(tmp_path / "engine.whl", "w") as z:
        z.writestr("toy_engine/__init__.py", "answer = 42")
        z.writestr("toy_engine.dist-info/licenses/COPYING", "GPL")

    def item(name, target, **k):
        file = tmp_path / name
        return s.Download(target, file.as_uri(), k.pop("sha256", hashlib.sha256(file.read_bytes()).hexdigest()), **k)
    return item


def test_files_and_programs_arrive_and_a_second_run_loads_nothing(shop, tmp_path, capsys, monkeypatch):
    runtime = tmp_path / "runtime"
    items = [shop("model.bin", "models/m.bin"), shop("engine.whl", "engine", unpack=True, note="GPL")]
    assert s.missing(runtime, items) == items
    assert s.setup(runtime, items) == 0
    assert (runtime / "models/m.bin").read_bytes() == b"model"
    assert (runtime / "engine/toy_engine.dist-info/licenses/COPYING").read_text() == "GPL"
    assert s.missing(runtime, items) == [] and "GPL" in capsys.readouterr().out
    monkeypatch.setattr(s.urllib.request, "urlopen", lambda *a, **k: pytest.fail("loaded again"))
    assert s.setup(runtime, items) == 0


@pytest.mark.parametrize("name,unpack", [("model.bin", False), ("engine.whl", True)])
def test_a_wrong_checksum_installs_nothing(shop, tmp_path, name, unpack):
    item = shop(name, "thing", unpack=unpack, sha256="0" * 64)
    assert s.setup(tmp_path / "runtime", [item]) == 1
    assert not (tmp_path / "runtime/thing").exists() and s.missing(tmp_path / "runtime", [item]) == [item]


def test_a_new_version_replaces_the_old_program_completely(shop, tmp_path):
    runtime = tmp_path / "runtime"
    s.setup(runtime, [shop("engine.whl", "engine", unpack=True)])
    with zipfile.ZipFile(tmp_path / "engine.whl", "w") as z:
        z.writestr("other/__init__.py", "")
    new = shop("engine.whl", "engine", unpack=True)
    assert s.missing(runtime, [new]) == [new]
    s.setup(runtime, [new])
    assert (runtime / "engine/other").is_dir() and not (runtime / "engine/toy_engine").exists()


@pytest.mark.parametrize("system,machine", [("linux", "x86_64"), ("darwin", "arm64")])
def test_every_supported_machine_gets_piper(system, machine):
    [piper] = [d for d in s.downloads(system, machine) if d.unpack]
    assert machine in piper.url and "GPL" in piper.note


def test_an_unsupported_machine_is_told_so():
    with pytest.raises(SystemExit, match="Piper"):
        s.downloads("win32", "AMD64")


def test_everything_is_pinned():
    for d in s.downloads("linux", "x86_64"):
        assert len(d.sha256) == 64 and d.url.startswith("https://") and "/main/" not in d.url and "latest" not in d.url


def test_no_gpl_program_is_a_dependency():
    """The project stays permissively licensed, Piper is a download of its own."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    listed = project["project"]["dependencies"] + [d for group in project["dependency-groups"].values() for d in group]
    locked = {p["name"] for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]}
    assert not any("piper" in d or "espeak" in d for d in [*listed, *locked])


def test_the_python_packages_are_those_of_the_lock_file():
    import importlib.util
    spec = importlib.util.spec_from_file_location("wheels", ROOT / "scripts/wheels.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert json.loads(script.FILE.read_text()) == script.collect(), "run: uv run python scripts/wheels.py"


@pytest.mark.parametrize("minor", [13, 14])
def test_a_deck_gets_every_package_pinned_for_its_python(minor):
    items = s.wheels(minor)
    assert {"numpy", "onnxruntime", "transcribe-cpp-native", "websockets"} <= {d.target.rsplit("/", 1)[1] for d in items}
    assert all(len(d.sha256) == 64 and d.size and d.url.startswith("https://files.pythonhosted.org/") and d.target.startswith(f"python/cp3{minor}/") for d in items)


def test_an_unknown_python_is_told_so():
    with pytest.raises(SystemExit, match="update the plugin"):
        s.wheels(99)


def test_progress_counts_over_everything_and_ends_complete(shop, tmp_path, monkeypatch):
    seen = []
    items = [replace(shop("model.bin", "m.bin"), size=5), replace(shop("engine.whl", "engine", unpack=True), size=(tmp_path / "engine.whl").stat().st_size)]
    monkeypatch.setenv("DECKOTRON_APP", "1")
    old = tmp_path / "runtime/python/cp39/numpy"
    old.mkdir(parents=True)
    assert s.setup(tmp_path / "runtime", items, lambda event, **k: seen.append((event, k))) == 0
    done = [k["done"] for _, k in seen]
    assert done == sorted(done) and done[0] == 0 and done[-1] == seen[-1][1]["all"] == sum(d.size for d in items)
    assert (tmp_path / "runtime/ready").read_text() == Path(sys.executable).resolve().name and not old.exists()


@pytest.mark.parametrize("why,reason", [("space", "space"), ("network", "network")])
def test_what_goes_wrong_is_said_and_nothing_counts_as_ready(shop, tmp_path, monkeypatch, why, reason):
    seen = []
    monkeypatch.setenv("DECKOTRON_APP", "1")
    item = replace(shop("model.bin", "m.bin"), size=5)
    if why == "space":
        monkeypatch.setattr(s.shutil, "disk_usage", lambda path: SimpleNamespace(free=1))
    else:
        (tmp_path / "model.bin").unlink()
    assert s.setup(tmp_path / "runtime", [item], lambda event, **k: seen.append((event, k))) == 1
    assert seen[-1][0] == "failed" and seen[-1][1]["reason"] == reason and not (tmp_path / "runtime/ready").exists()


def test_the_menu_has_its_texts_before_anything_was_loaded(tmp_path):
    """The Decky plugin shows settings and texts with SteamOS' bare Python."""
    done = subprocess.run([sys.executable, "-S", "-m", "deckotron", "describe", "--runtime", str(tmp_path)], capture_output=True, text=True,
                          env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}, timeout=20)
    assert done.returncode == 0 and json.loads(done.stdout)["ui"]["setup"] == "Set up", done.stderr


def test_an_interrupted_download_goes_on_inside_the_file(tmp_path):
    import http.server
    import threading
    content, asked = bytes(range(256)) * 40, []

    class Shop(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.headers.get("Range"))
            start = int(asked[-1][6:-1]) if asked[-1] and self.path == "/good" else 0
            if start >= len(content):
                self.send_error(416)
                return
            self.send_response(206 if start else 200)
            self.end_headers()
            self.wfile.write(content[start:])

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for path, there in (("good", content[:1000]), ("good", b""), ("good", content), ("cannot", content[:1000])):
            part = tmp_path / "x.part"
            part.unlink(missing_ok=True)
            if there:
                part.write_bytes(there)
            assert list(s._load(f"http://127.0.0.1:{server.server_port}/{path}", part))[0] == len(there) and part.read_bytes() == content
        assert asked == ["bytes=1000-", None, f"bytes={len(content)}-", "bytes=1000-"]
    finally:
        server.shutdown()
