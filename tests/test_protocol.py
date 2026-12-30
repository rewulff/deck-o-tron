import json

import pytest

from deckotron import protocol as p


@pytest.mark.parametrize("raw,want", [
    ('{"type":"hello","v":1,"body":"browser"}', p.Hello(1, "browser")),
    ('{"type":"press","turn":3}', p.Press(3)),
    ('{"type":"release","turn":3}', p.Release(3)),
    ('{"type":"played","turn":3}', p.Played(3)),
    ('{"type":"confirm","turn":3,"id":2,"yes":true}', p.Confirm(3, 2, True)),
    ('{"type":"settings","name":"color","value":"blue"}', p.Settings("color", "blue")),
])
def test_body_messages(raw, want):
    assert p.decode(raw) == want


@pytest.mark.parametrize("raw", [
    "", "nope", "[]", "{}", '{"type":"rm"}', '{"type":"press"}', '{"type":"press","turn":"3"}',
    '{"type":"press","turn":true}', '{"type":"press","turn":-1}', '{"type":"hello","v":1}', '{"type":"settings","name":"voice"}', '{"type":"confirm","turn":3,"yes":true}', '{"type":"confirm","turn":3,"id":1,"yes":1}',
    '{"type":"settings","name":"voice","value":1}',
])
def test_bad_messages_are_rejected(raw):
    with pytest.raises(p.ProtocolError):
        p.decode(raw)


def test_unknown_fields_are_ignored_so_that_a_newer_body_still_works():
    assert p.decode('{"type":"press","turn":1,"future":"x"}') == p.Press(1)


def test_audio_frame_carries_its_turn():
    assert p.decode(p.audio_frame(7, b"\x01\x02")) == p.Audio(7, b"\x01\x02")


@pytest.mark.parametrize("raw", [b"", b"\x01\x00\x00", b"\x01\x00\x00\x00\x05"])
def test_broken_audio_frames_are_rejected(raw):
    with pytest.raises(p.ProtocolError):
        p.decode(raw)


def test_brain_messages_are_plain_json_with_a_type():
    assert json.loads(p.encode("show", turn=2, text="Größe")) == {"type": "show", "turn": 2, "text": "Größe"}
