"""The developer mode's other end: the record arrives whole, versions are offered, and nobody without the code can take part."""
import hashlib
import importlib.util
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from deckotron import workshop as w

spec = importlib.util.spec_from_file_location("workshop_script", Path(__file__).resolve().parent.parent / "scripts/workshop.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


@pytest.fixture
def computer(tmp_path):
    folder, servers = tmp_path / "computer", []

    def begin(port=0):
        server = script.serve(folder, "127.0.0.1", port, say=lambda *_, **__: None)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    server = begin()
    yield folder, f"127.0.0.1:{server.server_port}/{script.code_of(folder)}", server, begin
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def deck(tmp_path):
    (tmp_path / "deck/trace").mkdir(parents=True)
    return tmp_path / "deck"


def record(deck, text, day="2026-12-31"):
    with (deck / f"trace/{day}.jsonl").open("a") as out:
        out.write(text)


def arrived(folder):
    return {file.name: file.read_text() for file in (folder / "records").rglob("*.jsonl")}


def test_the_record_arrives_whole_also_after_a_break(computer, deck, monkeypatch):
    folder, typed, server, begin = computer
    monkeypatch.setattr(w, "PIECE", 7)
    w.connect(deck, typed.upper().replace("127.0.0.1", "http://127.0.0.1").replace("HTTP", "http"))
    assert (deck / "workshop.json").stat().st_mode & 0o077 == 0
    record(deck, "eins zwei drei ä\n")
    record(deck, "gestern\n", "2026-12-30")
    assert w.send(deck) and arrived(folder) == {"2026-12-31.jsonl": "eins zwei drei ä\n", "2026-12-30.jsonl": "gestern\n"}
    server.shutdown(), server.server_close()
    record(deck, "vier\n")
    assert not w.send(deck)
    begin(server.server_port)
    assert w.send(deck) and w.send(deck) and arrived(folder)["2026-12-31.jsonl"] == "eins zwei drei ä\nvier\n"
    kept = json.loads((deck / "workshop.json").read_text())
    (deck / "workshop.json").write_text(json.dumps(kept | {"sent": {}}))         # it forgot what was sent: nothing arrives twice
    assert w.send(deck) and arrived(folder)["2026-12-31.jsonl"] == "eins zwei drei ä\nvier\n"


def test_a_version_is_offered_and_can_be_fetched(computer, deck, tmp_path):
    folder, typed, *_ = computer
    w.connect(deck, typed)
    assert w.latest(w.stored(deck)) is None
    for version, content in (("0.9.0", b"old"), ("0.11.0", b"new")):
        (tmp_path / f"Deck-o-Tron-{version}.zip").write_bytes(content)
        script.put(folder, tmp_path / f"Deck-o-Tron-{version}.zip")
    offer = w.latest(w.stored(deck))
    with urllib.request.urlopen(offer["url"]) as reply:
        assert (offer["version"], hashlib.sha256(reply.read()).hexdigest()) == ("0.11.0", offer["sha256"])
    with urllib.request.urlopen(offer["url"].rpartition("/")[0] + "/deck-o-tron.zip") as reply:            # as people type it
        assert reply.read() == b"new"


@pytest.mark.parametrize("typed,why", [("{}/aaaa-bbbb-cccc", "workshop_wrong_code"), ("127.0.0.1:19/aaaa-bbbb-cccc", "workshop_unreached"), ("8.8.8.8:80/aaaa-bbbb-cccc", "workshop_bad_address"),
                                       ("example.com:80/aaaa-bbbb-cccc", "workshop_bad_address"), ("{}", "workshop_bad_address"), ("nonsense", "workshop_bad_address")])
def test_what_does_not_fit_is_not_kept(computer, deck, typed, why):
    with pytest.raises(ValueError, match=why):
        w.connect(deck, typed.format(computer[1].partition("/")[0]))
    assert w.stored(deck) == {} and w.send(deck)


def test_without_the_code_nothing_is_taken_and_no_answer_is_believed(computer, deck, monkeypatch):
    folder, typed, *_ = computer
    address = typed.partition("/")[0]
    for headers in ({}, {"X-Device": "abcdef", "X-File": "2026-12-31.jsonl", "X-At": "0", "X-Sign": w.sign("falsch", "record", "abcdef", "2026-12-31.jsonl", "0", b"x")}):
        with pytest.raises(urllib.error.HTTPError) as no:
            urllib.request.urlopen(urllib.request.Request(f"http://{address}/record", b"x", headers))
        assert no.value.code == 403
    code = script.code_of(folder)
    with pytest.raises(urllib.error.HTTPError) as no:           # even with the code: no way out of the folder
        urllib.request.urlopen(urllib.request.Request(f"http://{address}/record", b"x", {"X-Device": "abcdef", "X-File": "../../x", "X-At": "0", "X-Sign": w.sign(code, "record", "abcdef", "../../x", "0", b"x")}))
    assert no.value.code == 400 and not (folder / "records").exists()
    w.connect(deck, typed)
    said = json.dumps({"version": "9.9.9", "file": "evil.zip", "sha256": "0" * 64})
    for answer in ({"offer": said, "sign": "0" * 64}, {"offer": said, "sign": w.sign(code, "latest", "an old question", said)}, []):
        monkeypatch.setattr(w, "_ask", lambda *_, answer=answer: json.dumps(answer).encode())
        with pytest.raises(ValueError, match="workshop_wrong_code"):
            w.latest(w.stored(deck))


def test_nobody_gets_the_record_who_does_not_know_the_code(computer, deck, monkeypatch):
    w.connect(deck, computer[1])
    record(deck, "geheim\n")
    sent = []
    monkeypatch.setattr(w, "_ask", lambda url, data=None, headers=None: sent.append(data) or b'{"offer": "{}", "sign": "0", "size": 99}')
    assert not w.send(deck) and sent == [None]


def test_the_end_of_the_connection_ends_it(computer, deck):
    w.connect(deck, computer[1])
    w.connect(deck, "\n")
    record(deck, "danach\n")
    assert w.send(deck) and not (computer[0] / "records").exists() and w.stored(deck) == {} and script.code_of(computer[0]) not in (deck / "workshop.json").read_text()


def test_a_deck_that_comes_back_is_the_same_deck(computer, deck):
    w.connect(deck, computer[1])
    before = w.stored(deck)["device"]
    w.connect(deck, "")
    w.connect(deck, computer[1])
    assert w.stored(deck)["device"] == before


def test_old_records_go_and_the_self_test_judges_itself(computer, deck, capsys):
    folder, typed, server, _ = computer
    old = folder / "records/abcdef/2026-11-01.jsonl"
    old.parent.mkdir(parents=True)
    old.write_text("alt")
    os.utime(old, (time.time() - 31 * 86400,) * 2)
    w.connect(deck, typed)
    record(deck, "neu\n")
    assert w.send(deck) and not old.exists() and arrived(folder) == {"2026-12-31.jsonl": "neu\n"}
    assert script.self_test(typed) and "FAIL" not in capsys.readouterr().out
    assert not script.self_test(typed[:-3] + "zzz") and not script.self_test("127.0.0.1:19/aaaabbbbcccc")
