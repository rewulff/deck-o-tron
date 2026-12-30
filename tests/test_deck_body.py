"""The Deck body: button reports, the face it shows, and a spoken turn against a real WebSocket. Faked: button, sound, window."""
import asyncio
import json
import random
import struct
import time

import pytest
from websockets.asyncio.server import serve

from deckotron import protocol
from deckotron.answer import MOODS
from deckotron.deck import buttons
from deckotron.deck.body import EFFECT_S, OFFER_S, Body, Face, listen
from deckotron.deck.face import BUBBLE_W, COLOURS, POSITIONS, Glances, bubble_box, draw_eyes, eyes_box, pose, wrap


def report(low=0, high=0, kind=9):
    return struct.pack("<BBBBIII", 1, 0, kind, 64, 7, low, high) + bytes(44)


@pytest.mark.parametrize("name,low,high", [("L5", 1 << 15, 0), ("R5", 1 << 16, 0), ("L4", 0, 1 << 9), ("R4", 0, 1 << 10), ("View", 1 << 12, 0)])
def test_each_back_button_is_recognised_alone(name, low, high):
    assert buttons.pressed(report(low, high), name) is True
    assert buttons.pressed(report(~low & 0xFFFFFFFF, ~high & 0xFFFFFFFF), name) is False


@pytest.mark.parametrize("raw", [b"", b"\x01\x00\x09", report(0xFFFFFFFF, kind=4), b"\x02" + report(0xFFFFFFFF)[1:]])
def test_other_reports_say_nothing_about_buttons(raw):
    assert buttons.pressed(raw, "L5") is None


def test_wrapping_keeps_every_word_and_the_width():
    text = "Das Gehirn bin ich, die Finger bist du."
    lines = wrap(text, 12, len)
    assert " ".join(lines) == text and all(len(line) <= 12 for line in lines)
    assert wrap("", 12, len) == [] and wrap("Donaudampfschifffahrt", 5, len) == ["Donaudampfschifffahrt"]


def test_every_state_and_mood_has_its_own_face():
    looks = [pose(s) for s in ("idle", "offline", "listening", "thinking", "asking")] + [pose("answer", m) for m in MOODS]
    assert all(a != b for i, a in enumerate(looks) for b in looks[:i])


@pytest.mark.parametrize("position", POSITIONS)
@pytest.mark.parametrize("lines", [1, 7])
def test_eyes_and_bubble_fit_and_do_not_overlap_anywhere(position, lines):
    screen, p, height = (1280, 800), pose("answer", "alarmed"), lines * 34 + 42 + 52
    (ex, ey), (bx, by) = eyes_box(p, position, screen), bubble_box(BUBBLE_W, height, position, screen)
    assert 0 <= ex <= 1280 - p.width and 0 <= ey <= 800 - p.height
    assert 0 <= bx <= 1280 - BUBBLE_W and 0 <= by <= 800 - height
    assert by >= ey + p.height or by + height <= ey


def test_each_position_is_its_own_place():
    assert len({eyes_box(pose("answer"), position, (1280, 800)) for position in POSITIONS}) == 9


def answered(at, **settings):
    face = Face()
    face.settings(settings)
    face.state("speaking", at)
    face.bubble("Frage", "Antwort")
    face.state("idle", at)
    return face


@pytest.mark.parametrize("eyes,times", [("bubble", {5: (True, True), 11: (False, False)}),
                                        ("60", {5: (True, True), 11: (False, True), 59: (False, True), 61: (False, False)}),
                                        ("always", {11: (False, True), 10**6: (False, True)})])
def test_bubble_and_eyes_leave_independently(eyes, times):
    face = answered(1000, bubble="10", eyes=eyes)
    for after, expected in times.items():
        assert (face.readable(1000 + after), face.visible(1000 + after)) == expected


def test_a_long_bubble_keeps_the_eyes():
    assert answered(0, bubble="40", eyes="bubble").visible(39)


def test_eyes_without_a_bubble_are_the_small_resting_ones_and_grey_without_a_brain():
    face = answered(0, bubble="10", eyes="always")
    assert face.pose(5) == pose("answer") and face.pose(11) == pose("idle")
    face.online = False
    assert face.pose(11) == pose("offline")


def looks(position, seconds=3600, seed=1):
    """Every look in this time, as (across, down): where the eyes are compared with resting ones."""
    glances, seen, rest = Glances(random.Random(seed)), [], pose("idle")
    for tick in range(seconds * 10):
        p = glances.at(tick / 10, position)
        seen.append(None if p is None else (round(p.left_x - rest.left_x, 3), round(p.down, 3)))
    return seen


@pytest.mark.parametrize("position", POSITIONS)
def test_at_rest_the_eyes_look_into_the_screen_from_where_they_are(position):
    column, row = POSITIONS[position]
    seen = {look for look in looks(position) if look}
    assert (0, 0) in seen                                       # at the player
    if position == "center":
        assert len(seen) == 5                                   # and to every side
    else:
        (across, down), = seen - {(0, 0)}
        assert (across > 0, across < 0, down > 0, down < 0) == (column == 0, column == 1, row == 0, row == 1)


def test_looks_are_rare_and_short_so_that_the_game_is_left_alone():
    seen = looks("top-right")
    assert 0.02 < sum(map(bool, seen)) / len(seen) < 0.15 and not any(seen[:80])


def test_fire_and_tears_end_soon_after_the_voice():
    for mood in ("smug", "crying"):
        face = answered(0, bubble="40", eyes="always")
        face.mood = mood
        early, late = face.pose(EFFECT_S - 1), face.pose(EFFECT_S + 1)
        assert max(early.fire, early.tears) == 1 and late.fire == late.tears == 0
        assert late.left_top_out == early.left_top_out          # the look itself stays as long as the bubble


def test_a_question_looks_like_one_unless_it_comes_with_a_mood():
    face = Face()
    face.state("asking", 100)
    assert face.pose(101) == pose("asking")
    face.mood = "smug"
    assert face.pose(101) == pose("answer", "smug") and face.pose(100 + EFFECT_S + 1).fire == 0


@pytest.mark.parametrize("position", POSITIONS)
def test_looking_at_the_game_has_its_own_face_everywhere(position):
    face = Face()
    face.position = position
    face.state("looking", 0)
    sign = face.pose(1)
    assert all(sign != pose("answer", mood) for mood in MOODS) and face.visible(1)
    x, y = eyes_box(sign, position, (1280, 800))
    assert 0 <= x + sign.left_x * sign.width and x + (sign.right_x + sign.eye_w) * sign.width <= 1280


class Paper:
    """A canvas that only notes the colours used."""
    width, height = 1280, 800

    def __init__(self):
        self.colours = []

    def set_source_rgba(self, *colour):
        self.colours.append(colour[:3])

    def __getattr__(self, name):
        return lambda *a: None


@pytest.mark.parametrize("mood", MOODS)
@pytest.mark.parametrize("colour", COLOURS)
def test_the_chosen_colour_is_used_in_every_mood_and_grey_without_a_brain(colour, mood):
    paper, grey = Paper(), Paper()
    draw_eyes(paper, pose("answer", mood), colour=colour)
    assert set(COLOURS[colour]) <= set(paper.colours)
    draw_eyes(grey, pose("offline"), colour=colour, grey=True)
    assert not set(COLOURS[colour]) & set(grey.colours)


def test_before_the_first_dialog_only_always_shows_the_eyes():
    for eyes, shown in (("bubble", False), ("60", False), ("always", True)):
        face = Face()
        face.settings({"eyes": eyes})
        assert face.visible(5) is shown


class Mic:
    def __init__(self):
        self.open = False

    async def record(self):
        self.open = True
        try:
            while True:
                yield b"\x01\x00" * 320
                await asyncio.sleep(0.005)
        finally:
            self.open = False


class Speaker:
    def __init__(self):
        self.heard, self.stopped = [], 0

    async def start(self, rate):
        self.rate = rate

    async def play(self, pcm):
        self.heard.append(pcm)

    async def finish(self):
        await asyncio.sleep(0.01)

    async def stop(self):
        self.stopped += 1


@pytest.fixture
async def rig(unused_tcp_port):
    """A scripted brain and a body with fake sound."""
    inbox, sockets = asyncio.Queue(), []

    async def brain(ws):
        sockets.append(ws)
        async for raw in ws:
            await inbox.put(protocol.decode(raw))
            if isinstance(raw, str) and "hello" in raw:
                await ws.send(protocol.encode("welcome", v=1, ui={"using_tool": "Ich lese.", "offline": "Weg."}, locale="de-DE"))

    async with serve(brain, "127.0.0.1", unused_tcp_port):
        body = Body(f"ws://127.0.0.1:{unused_tcp_port}/ws", Mic(), Speaker(), Face())
        task = asyncio.create_task(body.run())

        async def next_of(kind):
            async with asyncio.timeout(3):
                while not isinstance(m := await inbox.get(), kind):
                    pass
                return m
        await next_of(protocol.Hello)
        await settle(lambda: body.connected)        # the welcome has arrived: only now does a press count
        yield body, sockets, next_of
        task.cancel()
        await asyncio.wait([task])


async def settle(condition):
    async with asyncio.timeout(3):
        while not condition():
            await asyncio.sleep(0.005)


async def test_a_turn_from_button_to_played(rig):
    body, sockets, next_of = rig
    await body.button(True)
    turn = (await next_of(protocol.Press)).turn
    assert (await next_of(protocol.Audio)).turn == turn and body.mic.open
    await body.button(False)
    assert (await next_of(protocol.Release)).turn == turn
    await settle(lambda: not body.mic.open)
    ws = sockets[-1]
    await ws.send(protocol.encode("heard", turn=turn, text="Frage"))
    await ws.send(protocol.encode("show", turn=turn, text="Antwort"))
    await ws.send(protocol.encode("speech", turn=turn, rate=22050))
    await ws.send(protocol.audio_frame(turn, b"\x05\x00"))
    await ws.send(protocol.encode("speech_end", turn=turn))
    assert (await next_of(protocol.Played)).turn == turn
    assert body.speaker.heard == [b"\x05\x00"] and (body.face.heard, body.face.text) == ("Frage", "Antwort")


async def test_a_press_silences_the_speaker_and_late_messages_are_dropped(rig):
    body, sockets, next_of = rig
    await body.button(True)
    old = (await next_of(protocol.Press)).turn
    await body.button(False)
    await body.button(True)
    new = (await next_of(protocol.Press)).turn
    assert new > old and body.speaker.stopped >= 2
    await sockets[-1].send(protocol.encode("show", turn=old, text="alt"))
    await sockets[-1].send(protocol.audio_frame(old, b"\x05\x00"))
    await sockets[-1].send(protocol.encode("show", turn=new, text="neu"))
    await settle(lambda: body.face.text == "neu")
    assert body.speaker.heard == []


async def test_yes_and_no_count_only_while_something_is_asked(rig):
    body, sockets, next_of = rig
    await body.button(True)
    turn = (await next_of(protocol.Press)).turn
    await body.button(False)
    await body.decide("L4")                                             # nothing was asked yet
    for number, button, yes in ((1, "L4", True), (2, "R4", False)):
        await sockets[-1].send(protocol.encode("state", turn=turn, state="asking"))
        await sockets[-1].send(protocol.encode("ask", turn=turn, id=number, text="Bildrate auf 40?", yes="Ja", no="Nein"))
        await settle(lambda: body.face.keys)
        assert body.face.keys == (("L4", "Ja"), ("R4", "Nein")) and body.face.text == "Bildrate auf 40?"
        await body.decide("R5")                                         # not one of the two
        await body.decide(button)
        assert await next_of(protocol.Confirm) == protocol.Confirm(turn, number, yes)
        await body.decide(button)                                       # a second press does not count twice
        await sockets[-1].send(protocol.encode("state", turn=turn, state="thinking"))
        await settle(lambda: body.face.name == "thinking")
    assert body.face.keys == ()


async def test_no_takes_back_what_was_done_while_the_bubble_stands(rig, monkeypatch):
    body, sockets, next_of = rig
    await body.button(True)
    turn = (await next_of(protocol.Press)).turn
    await body.button(False)

    async def told(**extra):
        for kind, values in (("state", {"state": "speaking"}), ("show", {"text": "Notiert: 4711"}), ("offer", {"id": 5, "label": "Doch nicht"}), *extra.items()):
            await sockets[-1].send(protocol.encode(kind, turn=turn, **values))
        await settle(lambda: body.face.offer)
    await told()
    assert body.face.offer == (("R4", "Doch nicht"),) and body.face.offered(time.monotonic())
    await body.decide("L4")                                             # Yes means nothing here
    await body.decide("R4")
    assert await next_of(protocol.Confirm) == protocol.Confirm(turn, 5, False) and body.face.offer == ()
    await told()
    await sockets[-1].send(protocol.encode("state", turn=turn, state="idle"))
    await settle(lambda: body.face.name == "idle")
    now = time.monotonic()
    assert body.face.offered(now + OFFER_S - 1) and not body.face.offered(now + OFFER_S + 1)       # then the button belongs to the game again
    await body.button(True)
    assert body.face.offer == ()


@pytest.mark.parametrize("talk", buttons.TALK)
def test_yes_and_no_never_share_a_button_with_talking(talk):
    yes, no = buttons.answers(talk)
    assert buttons.split(talk)[1] not in (yes, no) and yes[0] == "L" and no[0] == "R"


async def played(monkeypatch, talk, presses, expected):
    """What the body is told when these (button, down, pause) events happen."""
    monkeypatch.setattr("deckotron.deck.body.HOLD_S", 0.03)
    seen = []

    class Recorder:
        talk_button = talk

        async def button(self, down):
            seen.append(down)

        async def decide(self, name):
            seen.append(name)

        def touch(self):
            pass

        async def untouch(self):
            pass

    async def events():
        for name, down, pause in presses:
            yield name, down
            await asyncio.sleep(pause)
        await asyncio.sleep(9)
    task = asyncio.create_task(listen(Recorder(), events))
    await asyncio.sleep(sum(pause for *_, pause in presses) + 0.15)
    task.cancel()
    await asyncio.wait([task])
    assert seen == expected


async def test_holding_talks_a_tap_does_nothing_and_other_buttons_decide(monkeypatch):
    await played(monkeypatch, "L5", [("L5", True, 0), ("L5", False, 0.05), ("R4", True, 0), ("R4", False, 0), ("L5", True, 0.1), ("L5", False, 0)],
                 ["R4", True, False])


async def test_with_the_view_button_the_back_buttons_belong_to_the_game(monkeypatch):
    alone = [("L5", True, 0.1), ("L5", False, 0), ("L4", True, 0), ("L4", False, 0), ("R4", True, 0), ("R4", False, 0)]
    await played(monkeypatch, "View+L5", alone, [])
    await played(monkeypatch, "View+L5", [("View", True, 0), *alone, ("View", False, 0), *alone], [True, False, "L4", "R4"])


async def test_letting_go_of_view_first_does_not_keep_the_microphone_open(monkeypatch):
    await played(monkeypatch, "View+L5", [("View", True, 0), ("L5", True, 0.1), ("View", False, 0), ("L5", False, 0)], [True, False])


async def test_a_new_position_is_shown_at_once(rig):
    body, sockets, _ = rig
    for position in ("left", "bottom"):
        await sockets[-1].send(protocol.encode("welcome", v=1, ui={"changed": "Hier."}, settings={"position": position, "button": "R4"}))
        await settle(lambda: body.face.position == position)
    assert body.talk_button == "R4" and body.face.text == "Hier." and body.face.visible(asyncio.get_running_loop().time())


async def test_it_comes_back_after_the_brain_was_gone(rig):
    body, sockets, next_of = rig
    await body.button(True)
    await sockets[-1].close()
    await next_of(protocol.Hello)
    await settle(lambda: not body.mic.open)
    await settle(lambda: body.connected)
    await body.button(False)
    await body.button(True)
    await next_of(protocol.Press)


async def test_the_first_sound_is_not_lost_and_nothing_leaves_before_the_button_was_held(rig):
    body, sockets, next_of = rig
    body.touch()
    await settle(lambda: body.mic.open)
    await asyncio.sleep(0.05)
    await body.button(True)
    turn = (await next_of(protocol.Press)).turn         # the first message of all
    first = await next_of(protocol.Audio)
    assert first.turn == turn and len(first.pcm) > 640 * 3
    await body.button(False)
    await settle(lambda: not body.mic.open)


async def test_after_a_tap_the_microphone_is_off_and_nothing_was_sent(rig):
    body, sockets, next_of = rig
    body.touch()
    await settle(lambda: body.mic.open)
    await body.untouch()
    assert not body.mic.open
    await body.button(True)
    assert isinstance(await next_of((protocol.Press, protocol.Audio)), protocol.Press)
    await body.button(False)


async def test_it_does_not_listen_to_its_own_voice(rig):
    body, *_ = rig
    body.face.state("speaking", 0)
    body.touch()
    await asyncio.sleep(0.02)
    assert not body.mic.open


def test_steps_to_follow_stay_longer_than_an_answer():
    face = Face()
    face.settings({"bubble": "10"})
    face.bubble("", "Schritte", 120)
    face.state("idle", 0)
    assert face.readable(100) and not face.readable(130)
    face.bubble("", "Antwort")
    assert not face.readable(100)
