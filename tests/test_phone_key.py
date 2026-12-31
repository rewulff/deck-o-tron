"""Entering a key with the phone: what goes over the network, and that it works once."""
import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request

import pytest

from deckotron import phone_key as p
from deckotron.companion import LOCALES

KEY = "sk-ant-api03-" + "aB3_" * 24


@pytest.fixture
def page():
    threads = []

    def begin(kind="anthropic", open_s=5.0):
        events = []
        thread = threading.Thread(target=p.receive, args=(kind, LOCALES["de-DE"]["ui"], "de-DE"), kwargs={"say": lambda **event: events.append(event), "address": "127.0.0.1", "open_s": open_s})
        thread.start()
        threads.append(thread)
        while not events:
            time.sleep(0.01)
        url, _, pad = events[0]["link"].partition("#")
        return url, base64.urlsafe_b64decode(pad), events, thread
    yield begin
    for thread in threads:
        thread.join(6)


def send(url, body):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, body), timeout=5) as reply:
            return reply.status
    except urllib.error.HTTPError as no:
        return no.code


def mixed(key, pad):
    return base64.b64encode(bytes(a ^ b for a, b in zip(key.encode(), pad, strict=False)))


def test_the_key_arrives_once_and_never_in_the_open(page):
    url, pad, events, thread = page()
    with urllib.request.urlopen(url) as reply:
        said, headers = reply.read().decode(), reply.headers
    assert "default-src 'none'" in headers["Content-Security-Policy"] and headers["Cache-Control"] == "no-store" and "{" + "place" not in said and "platform.claude.com" in said
    assert base64.urlsafe_b64encode(pad).decode() not in said            # the page does not carry the secret of the QR code
    body = mixed(KEY, pad)
    assert KEY.encode() not in base64.b64decode(body) and b"sk-ant" not in base64.b64decode(body)
    assert send(url, body) == 200
    thread.join(5)
    assert events[-1] == {"event": "key", "key": KEY}
    with pytest.raises(OSError):
        urllib.request.urlopen(url, timeout=2)


@pytest.mark.parametrize("body", [b"", b"x!", base64.b64encode(b"noise" * 20)])
def test_noise_of_somebody_else_neither_counts_nor_ends_it_soon(page, body, monkeypatch):
    monkeypatch.setattr(p, "TRIES", 3)
    url, pad, events, thread = page()
    assert [send(url, body), send(url, body)] == [422, 422] and len(events) == 1
    assert send(url, mixed(KEY, pad)) == 200
    thread.join(5)
    assert events[-1]["key"] == KEY
    url, _, events, thread = page()
    assert [send(url, body) for _ in range(3)] == [422] * 3
    thread.join(5)
    assert events[-1] == {"event": "ended", "problem": "phone_ended"}


def test_other_addresses_are_not_there_and_do_not_end_it(page):
    url, pad, events, thread = page()
    root = re.match(r"http://[^/]+", url)[0]
    assert [send(root + path, b"x") for path in ("/", "/elsewhere")] == [404, 404] and send(url, b"x" * 5000) == 404
    assert send(url, mixed(KEY, pad)) == 200
    thread.join(5)
    assert events[-1]["key"] == KEY


def test_nobody_comes(page):
    _, _, events, thread = page(open_s=0.2)
    thread.join(5)
    assert events[-1] == {"event": "ended", "problem": "phone_ended"}


def test_every_text_of_it_is_there():
    for locale in LOCALES.values():
        for kind in ("anthropic", "openai", "own"):
            told = []
            p.receive(kind, locale["ui"], say=lambda told=told, **event: told.append(event), address="127.0.0.1", open_s=0)
            assert told[0]["event"] == "link" and len(json.dumps(told[0])) < 460            # still an easy QR code
