"""Which brain thinks: what may be typed, where the key lies, and that it never leaves by the wrong door."""
import http.server
import io
import json
import stat
import threading

import pytest

from deckotron import __main__ as main
from deckotron import which_brain as w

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
    assert menu(None) == {"kind": "own", "address": address, "model": "a", "place": "127.0.0.1",
                          "last": {"kind": "own", "address": address, "model": "a", "has_key": True}}
    assert menu("try", kind="own", address=address, key=None)["models"] == ["a", "b"]           # with the one that is kept
    menu("try", kind="own", address=address.replace("127.0.0.1", "localhost"), key=None)
    assert asked[-1] is None                                                                    # another address does not get it
    assert menu("use", kind="claude") == {} and (menu(None)["kind"], menu(None)["last"]["has_key"]) == ("claude", True)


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
