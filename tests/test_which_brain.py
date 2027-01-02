"""Which brain thinks: what may be typed, where the key lies, and that it never leaves by the wrong door."""
import http.server
import io
import json
import re
import shutil
import stat
import subprocess
import threading
from pathlib import Path

import pytest

from deckotron import __main__ as main
from deckotron import which_brain as w
from deckotron.small import is_small

HOME = "http://192.168.1.20:8080"


def test_claude_code_unless_chosen_otherwise(tmp_path):
    assert w.load(tmp_path) == w.Which() and w.Which().place == "Anthropic"
    for broken in ("{", "[]", '{"kind": "other"}', '{"wrong": 1}'):
        (tmp_path / "brain.json").write_text(broken)
        assert w.load(tmp_path).kind == "claude"


@pytest.mark.parametrize("kind,address,expected", [("own", HOME, HOME + "/v1"), ("own", HOME + "/v1/", HOME + "/v1"), ("own", HOME + "/v1/chat/completions", HOME + "/v1"),
                                                   ("own", "https://x.example/api", "https://x.example/api"), ("openai", "http://evil.example", w.OPENAI), ("claude", "http://x", "")])
def test_addresses_as_people_type_them(kind, address, expected):
    assert w.tidy(kind, address, " m ").address == expected


@pytest.mark.parametrize("kind,address", [("own", ""), ("own", "http://api.example.com"), ("own", "ftp://192.168.1.20"), ("other", HOME)])
def test_addresses_that_do_not_work(kind, address):
    with pytest.raises(ValueError, match="brain_bad_address"):
        w.tidy(kind, address, "m")


def test_only_the_user_can_read_the_key_and_it_is_used_for_no_other_address(tmp_path):
    home, other = w.tidy("own", HOME, "m"), w.tidy("own", "https://other.example/v1", "m")
    w.save(tmp_path, home, "geheim\n")
    file = w.key_file(tmp_path, home.address)
    assert file.read_text() == "geheim" and stat.S_IMODE(file.stat().st_mode) == 0o600 and "geheim" not in (tmp_path / "brain.json").read_text()
    assert w.key_file(tmp_path, other.address) is None and w.key_file(tmp_path, "") is None
    w.save(tmp_path, w.tidy("own", HOME, "another model"))
    assert w.key_file(tmp_path, home.address)
    w.save(tmp_path, other)
    assert not (tmp_path / "brain.key").exists() and w.key_file(tmp_path, home.address) is None


def test_back_to_claude_for_a_while_loses_nothing(tmp_path):
    home = w.tidy("own", HOME, "m")
    w.save(tmp_path, home, "geheim")
    w.save(tmp_path, w.Which())
    assert w.load(tmp_path) == w.Which() and w.last(tmp_path) == home
    w.save(tmp_path, w.Which())
    w.save(tmp_path, w.last(tmp_path))
    assert w.load(tmp_path) == home and w.key_file(tmp_path, home.address).read_text() == "geheim"
    w.save(tmp_path, home, "")
    assert w.key_file(tmp_path, home.address) is None and not (tmp_path / "brain.key").exists()


@pytest.fixture
def shop():
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.headers.get("Authorization"))
            self.send_response(200 if self.headers.get("Authorization") == "Bearer good" else 401)
            self.end_headers()
            self.wfile.write(b'{"data": []}' if "/empty/" in self.path else b'{"data": [{"id": "b"}, {"id": "a"}]}')

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1", asked
    server.shutdown()


@pytest.fixture
def menu(tmp_path, monkeypatch, capsys):
    def say(action, **wish):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(wish) + "\n"))
        assert main.choose_brain(tmp_path, [action] if action else []) == 0
        said = capsys.readouterr()
        assert "good" not in said.out + said.err            # the key
        return json.loads(said.out)
    return say


def test_the_menu_tries_keeps_and_shows_it_without_the_key(shop, menu, tmp_path):
    address, asked = shop
    assert menu("try", kind="own", address=address, key="bad") == {"problem": "brain_bad_key"} and not (tmp_path / "brain.key").exists()
    assert menu("try", kind="own", address=address, key="good") == {"models": ["a", "b"]}
    assert menu("try", kind="own", address=address.replace("/v1", "/empty/v1"), key="good") == {"problem": "brain_no_list"}
    assert menu("use", kind="own", address=address, key="good") == {"problem": "brain_no_model"}
    assert menu("use", kind="own", address=address, key="good", model="a") == {}
    assert menu(None) == {"kind": "own", "address": address, "model": "a", "small": None, "place": "127.0.0.1",
                          "last": {"kind": "own", "address": address, "model": "a", "small": None, "has_key": True}, "sizes": menu(None)["sizes"]}
    assert menu("try", kind="own", address=address, key=None)["models"] == ["a", "b"]           # with the one that is kept
    menu("try", kind="own", address=address.replace("127.0.0.1", "localhost"), key=None)
    assert asked[-1] is None                                                                    # another address does not get it
    assert menu("use", kind="claude") == {} and (menu(None)["kind"], menu(None)["last"]["has_key"]) == ("claude", True)


def test_the_switch_has_the_last_word_and_without_it_the_name_tells(menu, tmp_path):
    for model, said, small in (("gemma4:latest", None, False), ("gemma4:latest", True, True), ("gemma4:e4b", None, True), ("gemma4:e4b", False, False), ("m", "yes", False)):
        assert menu("use", kind="own", address=HOME, key="", model=model, small=said) == {}
        assert w.load(tmp_path).is_small is small
    menu("use", kind="own", address=HOME, key="", model="gemma4:latest", small=True)
    menu("use", kind="claude")
    assert menu(None)["last"]["small"] is True and not w.load(tmp_path).is_small           # it is offered again as it was
    menu("use", kind="own", address=HOME, key="", model="another")
    assert not w.load(tmp_path).is_small


def test_a_choice_from_before_the_switch_goes_on(tmp_path):
    for model, small in (("qwen3.5:4b", True), ("deepseek-flash", False)):
        (tmp_path / "brain.json").write_text(json.dumps({"kind": "own", "address": HOME + "/v1", "model": model}))
        assert (w.load(tmp_path).model, w.load(tmp_path).is_small) == (model, small)


def test_the_menu_reads_a_name_as_we_do(menu):
    """The rule goes to the menu as text and is used by JavaScript there."""
    node, names = shutil.which("node"), ["gemma4:e4b", "gemma4:latest", "Qwen4-35B-A3B", "some-model-4bit", "gemma-4-12B-it", "Bonsai-1.7B", "deepseek-r1:8b", ""]
    if not node:
        pytest.skip("needs node")
    rule = re.search(r"const smallByName = .*?\n};", (Path(__file__).parents[1] / "plugin/src/index.tsx").read_text(encoding="utf-8"), re.S).group()
    rule = rule.replace("model: string, sizes: Brain[\"sizes\"]", "model, sizes").replace("sizes!", "sizes")
    script = f"{rule} console.log(JSON.stringify({json.dumps(names)}.map((name) => smallByName(name, {json.dumps(menu(None)['sizes'])}))))"
    said = json.loads(subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout)
    assert said == [is_small(name) for name in names] and True in said and False in said


def test_nobody_at_home(menu):
    assert menu("try", kind="own", address="http://127.0.0.1:9", key="") == {"problem": "brain_unreached"}


def test_a_gateway_that_names_no_models_offers_those_used_before(shop, menu, tmp_path):
    empty = shop[0].replace("/v1", "/empty/v1")
    for model in ("one", "two", "one"):
        menu("use", kind="own", address=empty, key="good", model=model)
    assert menu("try", kind="own", address=empty, key=None) == {"models": ["one", "two"], "known": True}
    menu("use", kind="claude")
    assert menu("try", kind="own", address=empty, key=None)["models"] == ["one", "two"]
    assert menu("try", kind="own", address=shop[0].replace("/v1", "/other/empty/v1"), key="good") == {"problem": "brain_no_list"}


def test_who_chooses_no_model_gets_the_small_one_and_an_update_can_change_it(tmp_path, monkeypatch):
    w.save(tmp_path, w.tidy("anthropic", "", ""), "geheim")
    assert w.load(tmp_path).model == "claude-haiku-5-5" == w.last(tmp_path).model
    monkeypatch.setitem(w.SUGGESTED, "anthropic", "claude-haiku-9")
    assert w.load(tmp_path).model == "claude-haiku-9"
    w.save(tmp_path, w.tidy("anthropic", "", "claude-something"))
    assert w.load(tmp_path).model == "claude-something"


def test_a_wrong_key_is_told_before_it_is_kept(menu, tmp_path, monkeypatch):
    def models(which, key):
        if key.read_text() != "good":
            raise ValueError("brain_bad_key")
        return ["m"]
    monkeypatch.setattr(w, "models", models)
    assert menu("use", kind="anthropic", key="bad") == {"problem": "brain_bad_key"} and not (tmp_path / "brain.key").exists()
    assert menu("use", kind="anthropic", key=" good\n") == {} and menu(None)["model"] == "claude-haiku-5-5"


def test_claude_with_a_key_has_an_address_of_its_own_and_suggests_the_model_that_was_tried(shop, tmp_path, monkeypatch):
    claude = w.tidy("anthropic", "http://elsewhere", "m")
    assert claude.address == "https://api.anthropic.com/v1" and claude.place == "Anthropic"
    seen = []

    class Opener:
        def open(self, request, timeout):
            seen.append({name.lower(): value for name, value in request.header_items()})
            return io.BytesIO(json.dumps({"data": [{"id": "claude-a"}, {"id": "claude-haiku-5-5"}, {"id": "claude-z"}]}).encode())
    monkeypatch.setattr(w.urllib.request, "build_opener", lambda *_: Opener())
    (tmp_path / "key").write_text("geheim")
    assert w.models(claude, tmp_path / "key") == ["claude-haiku-5-5", "claude-a", "claude-z"]
    assert seen[0]["x-api-key"] == "geheim" and "authorization" not in seen[0]
