import asyncio
import json
import sys
from pathlib import Path

import pytest

from deckotron import account as a


@pytest.fixture
def cli(tmp_path):
    file = tmp_path / "claude"
    file.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{Path(__file__).with_name("fake_login.py")}" "$@"\n')
    file.chmod(0o755)
    return str(file)


async def signing_in(cli, *codes, close=False):
    """Runs a login, types the codes once the links are there, returns all events."""
    reader, events = asyncio.StreamReader(), []

    def say(**event):
        events.append(event)
        if event["event"] in ("links", "problem") and queue:
            reader.feed_data(queue.pop(0).encode() + b"\n")
        elif close:
            reader.feed_eof()
    queue = list(codes)
    async with asyncio.timeout(8):
        result = await a.login(reader, cli, say)
    return result, events


async def test_a_code_from_the_phone_signs_in(cli):
    result, events = await signing_in(cli, "good#code")
    assert result == 0 and [e["event"] for e in events] == ["links", "done"]
    assert "localhost" in events[0]["deck"] and events[0]["phone"] == "https://claude.ai/oauth/authorize?z-abc"
    assert events[1] == {"event": "done", "ok": True, "text": "Login successful."}


async def test_a_mistyped_code_can_be_tried_again(cli):
    result, events = await signing_in(cli, "half", "good#code")
    assert result == 0 and [e["event"] for e in events] == ["links", "problem", "done"]
    assert "full code" in events[1]["text"]


async def test_a_refused_code_ends_with_the_reason(cli):
    result, events = await signing_in(cli, "expired#code")
    assert result == 1 and events[-1] == {"event": "done", "ok": False, "text": "Couldn't log in: expired"}


async def test_closing_the_window_ends_the_cli(cli):
    result, events = await signing_in(cli, close=True)
    assert result == 1 and events[-1]["ok"] is False


async def test_without_the_deck_link_the_phone_still_works(cli, monkeypatch):
    monkeypatch.setenv("FAKE_LOGIN", "nobrowser")
    _, events = await signing_in(cli, "good#code")
    assert events[0]["deck"] == "" and events[-1]["ok"]


async def test_a_foreign_link_is_never_shown(cli, monkeypatch):
    monkeypatch.setenv("FAKE_LOGIN", "evil")
    result, events = await signing_in(cli)
    assert result == 1 and "evil" not in json.dumps(events)


@pytest.mark.parametrize("link,ok", [("https://claude.ai/x", True), ("https://platform.claude.com/x", True), ("http://claude.ai/x", False),
                                     ("https://claude.ai.evil.example/x", False), ("https://notclaude.ai/x", False), ("", False)])
def test_genuine(link, ok):
    assert a.genuine(link) is ok


@pytest.mark.parametrize("mode,expected", [("in", {"signed_in": True, "who": "someone@example.com", "plan": "max"}),
                                           ("out", {"signed_in": False}), ("broken", {"signed_in": False})])
async def test_account_says_who_is_signed_in_and_nothing_else(cli, monkeypatch, mode, expected):
    monkeypatch.setenv("FAKE_LOGIN", mode)
    assert await a.account(cli) == {"installed": True, **expected}


async def test_a_missing_cli(cli):
    assert await a.account("/nonexistent/claude") == {"installed": False, "signed_in": False}
    result, events = await signing_in("/nonexistent/claude")
    assert result == 1 and events[-1]["event"] == "done"


WINDOWS = {"five_hour": {"utilization": 0, "resetsAt": 1000, "status": "allowed"}, "seven_day": {"utilization": 0.12, "resetsAt": 9000}}


def test_limits_are_kept_until_their_window_is_reset(tmp_path):
    file = tmp_path / "limits.json"
    a.note_limits(file, {"unifiedWindows": WINDOWS, "usageScopes": {"others": {"x": {}}}})
    assert a.noted_limits(file, 500) == {"five_hour": {"used": 0.0, "resets": 1000}, "seven_day": {"used": 0.12, "resets": 9000}}
    assert list(a.noted_limits(file, 1500)) == ["seven_day"] and a.noted_limits(file, 9500) == {}


def test_the_documented_form_with_a_single_window_works_too():
    assert a.limits({"rateLimitType": "five_hour", "utilization": 0.5, "resetsAt": 7}) == {"five_hour": {"used": 0.5, "resets": 7}}


@pytest.mark.parametrize("info", [{}, {"unifiedWindows": []}, {"unifiedWindows": {"five_hour": None, "seven_day": {"utilization": "1"}}},
                                  {"rateLimitType": "overage", "utilization": 1, "resetsAt": 7}])
def test_unknown_or_missing_limits_are_not_an_error_and_keep_the_last_state(info, tmp_path):
    file = tmp_path / "limits.json"
    assert a.limits(info) == {} and a.noted_limits(file) == {}
    a.note_limits(file, {"unifiedWindows": WINDOWS})
    a.note_limits(file, info)
    assert len(a.noted_limits(file, 0)) == 2


def test_a_broken_file_shows_nothing(tmp_path):
    file = tmp_path / "limits.json"
    for text in ("", "[]", "{\"five_hour\": 3}"):
        file.write_text(text)
        assert a.noted_limits(file) == {}


@pytest.mark.parametrize("script,found,result", [("exit 0", True, 0), ("echo no launcher; exit 1", True, 0), ("echo too old >&2; exit 1", False, 1)])
async def test_the_official_installer_counts_only_if_the_program_is_there(tmp_path, monkeypatch, capsys, script, found, result):
    (tmp_path / "install.sh").write_text(script)

    def find():
        if not found:
            raise a.BrainError("missing")
    monkeypatch.setattr(a, "find_claude", find)
    assert await a.install((tmp_path / "install.sh").as_uri()) == result
    assert found or "too old" in capsys.readouterr().err


async def test_without_a_network_the_installer_says_so(tmp_path, capsys):
    assert await a.install((tmp_path / "nothing").as_uri()) == 1 and "could not be fetched" in capsys.readouterr().err


@pytest.mark.parametrize("mode,failed", [("in", 0), ("stuck", 1), ("broken", 1)])
async def test_signing_out_counts_only_if_the_cli_confirms_it(cli, monkeypatch, tmp_path, capsys, mode, failed):
    monkeypatch.setenv("FAKE_LOGIN", mode)
    monkeypatch.setenv("FAKE_SIGNED_OUT", str(tmp_path / "out"))
    assert await a.logout(cli) == failed
    assert ("still signed in" in capsys.readouterr().err) == bool(failed)


async def test_signing_out_without_the_cli_is_a_failure_in_words(capsys):
    assert await a.logout("/nonexistent/claude") == 1 and "still signed in" in capsys.readouterr().err
