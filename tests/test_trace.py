"""The developer mode: what it writes down, what it must not, and that it is off."""
import json
import logging
import os
import time

import pytest

from deckotron import trace


@pytest.fixture(autouse=True)
def off_again():
    yield
    trace.switch(False)


def lines(runtime):
    return [json.loads(line) for file in (runtime / "trace").glob("*.jsonl") for line in file.read_text().splitlines()]


def test_nothing_is_written_unless_it_is_switched_on(tmp_path):
    trace.start(tmp_path, on=False)
    trace.note("heard", text="Hallo")
    assert not (tmp_path / "trace").exists()
    trace.switch(True)
    trace.note("heard", text="Hallo")
    trace.switch(False)
    trace.note("heard", text="Geheim")
    assert [entry["text"] for entry in lines(tmp_path)] == ["Hallo"]


def test_only_the_user_can_read_it_and_neither_keys_nor_pictures_are_in_it(tmp_path):
    trace.start(tmp_path, on=True)
    trace.note("request", talk=[{"content": [{"url": "data:image/jpeg;base64,QUJD"}]}, "mein Schlüssel ist sk-" + "ant-api03-abcdefgh_1"], header="Bearer geheim", long="x" * 50000)
    file = next((tmp_path / "trace").glob("*.jsonl"))
    said = file.read_text()
    assert file.stat().st_mode & 0o077 == 0 and file.parent.stat().st_mode & 0o077 == 0
    assert "QUJD" not in said and "abcdefgh" not in said and "geheim" not in said and len(said) < 10000


def test_after_a_week_it_is_gone_even_if_it_is_off(tmp_path):
    (tmp_path / "trace").mkdir()
    old, new = tmp_path / "trace/2026-12-01.jsonl", tmp_path / "trace/2026-12-30.jsonl"
    old.write_text("{}"), new.write_text("{}")
    os.utime(old, (time.time() - 8 * 86400,) * 2)
    trace.start(tmp_path, on=False)
    assert not old.exists() and new.exists()


def test_a_day_does_not_grow_without_end_and_a_full_disk_stops_nobody(tmp_path, monkeypatch):
    monkeypatch.setattr(trace, "LONGEST", 300)
    trace.start(tmp_path, on=True)
    for _ in range(50):
        trace.note("heard", text="Hallo")
    assert len(lines(tmp_path)) < 10
    (tmp_path / "file").write_text("")
    trace.start(tmp_path / "file", on=True)
    trace.note("heard", text="Hallo")


def test_warnings_belong_to_it_and_it_can_be_read_question_by_question(tmp_path):
    trace.start(tmp_path, on=True)
    logger, handler = logging.getLogger("deckotron.test"), trace.Warnings()
    logger.addHandler(handler)
    for text in ("Eins", "Zwei", "Drei"):
        trace.note("heard", text=text)
        logger.warning("held back")
    logger.removeHandler(handler)
    said = trace.readable(tmp_path, 2)
    assert "Eins" not in said and "text=Zwei" in said and said.count("held back") == 2
    assert "trace=on" in trace.readable(tmp_path / "nowhere")


def test_a_deck_that_never_restarts_forgets_as_well(tmp_path, monkeypatch):
    trace.start(tmp_path, on=True)
    trace.note("heard", text="heute")
    old = tmp_path / "trace/2026-12-01.jsonl"
    old.write_text("{}")
    os.utime(old, (time.time() - 8 * 86400,) * 2)
    trace.note("heard", text="noch heute")
    assert old.exists()
    monkeypatch.setattr(trace, "_day", "gestern")
    trace.note("heard", text="morgen")
    assert not old.exists() and len(lines(tmp_path)) == 3
