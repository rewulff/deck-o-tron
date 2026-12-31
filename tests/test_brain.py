"""Body and brain over a real WebSocket. Faked: the model, recognition and the voice."""
import asyncio
import json
import time

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from deckotron import protocol
from deckotron.brain import Brain, listen
from deckotron.companion import Choice
from deckotron.claude_session import BrainError, Done, Text, ToolUse, ModelGone

SECOND = b"\x00\x10" * 16000
UI = {"too_short": "kurz", "not_heard": "nichts", "brain": "kaputt", "model": "weg", "voice": "stumm", "changed": "Hier.", "yes": "Ja", "no": "Nein", "ask_spoken": "Soll ich?"}


class Model:
    def __init__(self):
        self.asked = []

    async def ask(self, text):
        self.asked.append(text)
        if text == "fail":
            raise BrainError("x")
        if text == "tool":
            yield ToolUse("mcp__deck__deck_status")
        if text == "change":
            self.confirmed = await self.brain.confirm("Bildrate auf 40?")
        if text == "change twice":
            self.both = [await self.brain.confirm("Eins?"), await self.brain.confirm("Zwei?")]
        if text == "blue":
            self.changed = await self.brain.adjust({"color": "blue"})
        if text == "tour":
            self.brain.start_tour()
        if text == "where":
            self.brain.pin("Einstellungen > Anzeige")
        if text == "silent":
            yield Text("<say></say><show>Nur Text.</show>")
        elif text == "slow":
            yield Text("<say>Anfang. Mitte")
            await asyncio.sleep(30)
        else:
            yield Text("<say>Eins. Zwei.</say><show>1, 2</show><mood>amused</mood>")
        yield Done({"output_tokens": 5})


class Voice:
    rate = 22050

    def speak(self, text):
        yield text.encode("utf-16-le")


class Companion:
    def __init__(self):
        self.session, self.voice, self.changes = Model(), Voice(), []
        self.locale = {"ui": UI | {"tour_next": "Weiter", "tour_stop": "Ende", "tour_bye": "Tschüss.", "battery_shown": "{percent} %, {remaining}", "battery_shown_short": "{percent} %"}, "speech_language": "de",
                       "low_battery": ["Noch {percent}."],
                       "tour": [{"mood": "smug", "show": "{button} halten.", "say": "Eins."}, {"mood": "crying", "show": "{yes} ja, {no} nein.", "say": "Zwei."}]}

    def transcribe(self, pcm):
        return Body.words

    stored_choice, choice, broken = None, Choice(), False

    def stored(self):
        return self.stored_choice

    def keep(self):
        self.stored_choice = self.choice

    def describe(self):
        return {"ui": UI, "settings": self.changes[-1:]}

    async def change(self, choice):
        if self.broken or choice.language == "broken":
            raise RuntimeError("x")
        self.changes.append(choice.color)
        self.choice = choice


class Body:
    def __init__(self, ws):
        self.ws, self.turn = ws, 0

    async def say(self, what, audio=SECOND):
        """Hold, talk, release. The fake recogniser hears whatever ``Body.words`` says."""
        self.turn += 1
        Body.words = what
        await self.ws.send(json.dumps({"type": "press", "turn": self.turn}))
        await self.ws.send(protocol.audio_frame(self.turn, audio))
        await self.ws.send(json.dumps({"type": "release", "turn": self.turn}))

    async def until(self, kind, **match):
        got = []
        async with asyncio.timeout(3):
            while True:
                raw = await self.ws.recv()
                m = {"type": "audio", "turn": protocol.decode(raw).turn, "pcm": protocol.decode(raw).pcm} if isinstance(raw, bytes) else json.loads(raw)
                got.append(m)
                if m["type"] == kind and all(m.get(k) == v for k, v in match.items()):
                    return got


@pytest.fixture
async def rig(tmp_path, unused_tcp_port):
    companion = Companion()
    model = companion.session
    brain = Brain(companion, tmp_path / "usage.json")
    model.brain = brain
    async with listen(brain, unused_tcp_port):
        watcher = asyncio.create_task(brain.watch_settings(0.01))
        yield f"ws://127.0.0.1:{unused_tcp_port}/ws", model, tmp_path, companion
        watcher.cancel()


@pytest.fixture
async def body(rig):
    async with connect(rig[0]) as ws:
        await ws.send('{"type":"hello","v":1,"body":"test"}')
        b = Body(ws)
        await b.until("welcome")
        yield b


def kinds(messages):
    return [m["type"] for m in messages]


async def test_a_spoken_turn_end_to_end(body, rig):
    await body.say("Hallo")
    got = await body.until("done")
    assert [m["state"] for m in got if m["type"] == "state"] == ["listening", "thinking", "speaking"]
    assert next(m for m in got if m["type"] == "heard")["text"] == "Hallo"
    assert [m["text"] for m in got if m["type"] == "show"] == ["1, 2"]
    assert b"".join(m["pcm"] for m in got if m["type"] == "audio").decode("utf-16-le") == "Eins.Zwei."
    assert kinds(got).index("speech") < kinds(got).index("audio") < kinds(got).index("speech_end")
    assert got[-1]["timings"]["first_audio"] >= 0
    await body.ws.send('{"type":"played","turn":1}')
    assert (await body.until("state"))[-1]["state"] == "idle"
    assert list(json.loads((rig[2] / "usage.json").read_text()).values())[0]["output_tokens"] == 5


async def test_a_silent_answer_sends_no_audio(body):
    await body.say("silent")
    got = await body.until("state", state="idle")
    assert "show" in kinds(got) and "audio" not in kinds(got) and "speech" not in kinds(got)


async def test_a_checked_way_is_not_reworded_and_only_for_this_answer(body):
    await body.say("where")
    assert {m["text"] for m in await body.until("done") if m["type"] == "show"} == {"Einstellungen > Anzeige"}
    await body.say("Hallo")
    assert {m["text"] for m in await body.until("done", turn=2) if m["type"] == "show"} == {"1, 2"}


@pytest.mark.parametrize("yes", [True, False])
async def test_a_question_is_answered_with_a_button(body, rig, yes):
    await body.say("change")
    asked = (await body.until("ask"))[-1]
    assert (asked["text"], asked["yes"], asked["no"]) == ("Bildrate auf 40?", "Ja", "Nein")
    await body.ws.send(json.dumps({"type": "confirm", "turn": 1, "id": asked["id"], "yes": yes}))
    got = await body.until("done")
    assert rig[1].confirmed is yes and "thinking" in [m.get("state") for m in got]


async def test_a_double_yes_never_answers_the_next_question(body, rig, monkeypatch):
    monkeypatch.setattr("deckotron.brain.CONFIRM_S", 0.3)
    await body.say("change twice")
    first = (await body.until("ask"))[-1]
    for _ in range(3):
        await body.ws.send(json.dumps({"type": "confirm", "turn": 1, "id": first["id"], "yes": True}))
    second = (await body.until("ask"))[-1]
    assert second["id"] != first["id"]
    await body.ws.send(json.dumps({"type": "confirm", "turn": 1, "id": first["id"], "yes": True}))
    await body.until("done")
    assert rig[1].both == [True, False]


async def test_silence_an_old_answer_and_a_new_press_all_mean_no(body, rig, monkeypatch):
    monkeypatch.setattr("deckotron.brain.CONFIRM_S", 0.1)
    await body.say("change")
    asked = (await body.until("ask"))[-1]
    for wrong in ({"turn": 0, "id": asked["id"]}, {"turn": 1, "id": asked["id"] - 1}, {"turn": 1, "id": asked["id"] + 1}):
        await body.ws.send(json.dumps({"type": "confirm", **wrong, "yes": True}))
    await body.until("done")
    assert rig[1].confirmed is False
    monkeypatch.setattr("deckotron.brain.CONFIRM_S", 30)
    del rig[1].confirmed
    await body.say("change")
    await body.until("ask")
    await body.say("Hallo")
    await body.until("done", turn=3)
    assert getattr(rig[1], "confirmed", False) is False


async def test_without_a_dialog_nobody_can_be_asked(rig):
    assert await rig[1].brain.confirm("?") is False


async def test_the_body_learns_about_tool_use(body):
    await body.say("tool")
    assert "tool" in kinds(await body.until("done"))


async def test_a_press_interrupts_the_answer_at_once(body):
    await body.say("slow")
    await body.until("audio")
    started = time.perf_counter()
    await body.say("Hallo")
    got = await body.until("done", turn=2)
    assert time.perf_counter() - started < 1
    after = got[next(i for i, m in enumerate(got) if m["type"] == "state" and m["turn"] == 2):]
    assert all(m["turn"] == 2 for m in after)


async def test_nothing_heard_and_too_short_never_reach_the_model(body, rig):
    await body.say("")
    assert (await body.until("hint"))[-1]["text"] == "nichts"
    await body.say("Hallo", audio=SECOND[:2000])
    assert (await body.until("hint"))[-1]["text"] == "kurz"
    assert rig[1].asked == []


async def test_a_failing_model_gives_a_hint_and_the_next_turn_works(body):
    await body.say("fail")
    got = await body.until("hint")
    assert got[-1]["text"] == "kaputt" and [m["mood"] for m in got if m["type"] == "mood"][-1:] == ["crying"]
    await body.say("Hallo")
    await body.until("done", turn=2)


async def test_a_dead_voice_still_shows_the_answer(body, monkeypatch):
    monkeypatch.setattr(Voice, "speak", lambda self, text: (_ for _ in ()).throw(RuntimeError("x")))
    await body.say("Hallo")
    got = await body.until("done")
    assert "show" in kinds(got) and any(m["type"] == "hint" and m["text"] == "stumm" for m in got)


async def test_new_settings_stop_the_answer_and_are_confirmed(body):
    await body.say("slow")
    await body.until("audio")
    await body.ws.send('{"type":"settings","name":"color","value":"blue"}')
    got = await body.until("welcome")
    assert "busy" in kinds(got) and got[-1]["settings"] == ["blue"]
    await body.say("Hallo")
    await body.until("done", turn=2)


async def test_failed_settings_leave_a_working_dialog(body, rig):
    rig[3].broken = True
    await body.ws.send('{"type":"settings","name":"color","value":"blue"}')
    assert (await body.until("welcome"))[-1]["settings"] == []
    await body.say("Hallo")
    await body.until("done")


async def test_a_new_volume_is_heard_at_once_and_a_press_ends_the_sample(body, rig):
    await body.say("Hallo")
    await body.until("done")
    rig[3].stored_choice = Choice(volume="200")
    got = await body.until("speech_end")
    assert kinds(got)[-3:] == ["speech", "audio", "speech_end"] and got[-1]["turn"] == 1
    await body.say("Hallo")
    await body.until("done", turn=2)


async def test_moving_the_eyes_makes_no_sound(body, rig):
    rig[3].stored_choice = Choice(position="left")
    await body.until("welcome")
    await body.say("Hallo")
    assert kinds(await body.until("done")).count("speech") == 1


async def test_settings_written_by_somebody_else_reach_the_body(body, rig):
    rig[3].stored_choice = Choice("en-US", "left", color="blue")
    assert (await body.until("welcome"))[-1]["settings"] == ["blue"]
    await body.say("Hallo")
    await body.until("done")


async def test_settings_that_fail_are_not_tried_forever(body, rig):
    rig[3].stored_choice = Choice("broken", "left")
    await body.until("welcome")
    await asyncio.sleep(0.05)
    await body.say("Hallo")
    assert kinds(await body.until("done")).count("busy") == 0


async def watching(rig, battery, limit="20"):
    rig[3].choice = Choice(battery=limit)
    return asyncio.create_task(rig[1].brain.watch_battery(lambda: battery, 0.01))


async def test_at_low_battery_it_speaks_up_once_and_the_next_dialog_works(body, rig):
    await body.say("Hallo")
    await body.until("done")
    await body.ws.send('{"type":"played","turn":1}')
    await body.until("state", state="idle")
    watcher = await watching(rig, {"state": "Discharging", "percent": 18, "remaining": "25 min"})
    got = await body.until("speech_end")
    assert [m["text"] for m in got if m["type"] == "hint"] == ["18 %, 25 min"] and {m["turn"] for m in got} == {1}
    assert b"".join(m["pcm"] for m in got if m["type"] == "audio").decode("utf-16-le") == "Noch 18."
    await body.say("Hallo")
    got = await body.until("done", turn=2)
    assert "hint" not in kinds(got) and not watcher.done()
    watcher.cancel()


async def press(body, asked, yes, turn=0):
    await body.ws.send(json.dumps({"type": "confirm", "turn": turn, "id": asked["id"], "yes": yes}))


async def test_the_tour_goes_step_by_step_and_ends_with_a_goodbye(body, rig):
    assert rig[1].brain.start_tour()                                    # before anything was ever said, as after the installation
    got = await body.until("ask")
    assert (got[-1]["text"], got[-1]["yes"], got[-1]["no"]) == ("L5 halten.", "Weiter 1/2", "Ende")
    assert [m["mood"] for m in got if m["type"] == "mood"] == ["smug"]
    await press(body, got[-1], True)
    second = (await body.until("ask"))[-1]
    assert second["text"] == "L4 ja, R4 nein."
    await press(body, second, True)
    assert "ask" not in kinds(await body.until("hint", text="Tschüss."))         # the last step may still be talking until then
    await body.until("speech_end")
    await body.say("Hallo")
    await body.until("done")


async def test_the_tour_begins_by_itself_only_the_very_first_time(rig):
    rig[1].brain.first_time = True
    async with connect(rig[0]) as ws:
        await ws.send('{"type":"hello","v":1,"body":"test"}')
        assert (await Body(ws).until("ask"))[-1]["text"] == "L5 halten."
    async with connect(rig[0]) as ws:
        await ws.send('{"type":"hello","v":1,"body":"test"}')
        body = Body(ws)
        await body.until("welcome")
        await body.say("Hallo")
        assert "ask" not in kinds(await body.until("done"))


async def test_the_tour_can_be_stopped_or_simply_talked_over(body, rig):
    rig[1].brain.start_tour()
    await press(body, (await body.until("ask"))[-1], False)
    assert "ask" not in kinds(await body.until("hint", text="Tschüss."))
    rig[1].brain.start_tour()
    await body.until("ask")
    await body.say("Hallo")
    got = await body.until("done", turn=1)
    assert "ask" not in kinds(got) and "listening" in [m.get("state") for m in got]


async def test_a_tour_asked_for_by_voice_waits_until_the_answer_was_heard(body, rig):
    await body.say("tour")
    got = await body.until("done")
    assert "ask" not in kinds(got)
    await body.ws.send('{"type":"played","turn":1}')
    asked = (await body.until("ask"))[-1]
    assert asked["turn"] == 1 and asked["text"] == "L5 halten."
    await press(body, asked, False, turn=1)
    await body.until("hint")


async def test_without_eyes_there_is_no_tour(rig):
    assert rig[1].brain.start_tour() is False


async def test_low_battery_never_talks_into_a_dialog(body, rig):
    await body.say("slow")
    await body.until("speech")
    watcher = await watching(rig, {"state": "Discharging", "percent": 5})
    await asyncio.sleep(0.1)
    await body.ws.send('{"type":"press","turn":2}')
    got = await body.until("state", state="listening")
    assert "hint" not in kinds(got) and not watcher.done()
    watcher.cancel()


async def test_garbage_does_not_end_the_connection(body):
    await body.ws.send("garbage")
    await body.ws.send(b"\x01")
    await body.say("Hallo")
    await body.until("done")


async def test_a_new_body_replaces_the_old_one(body, rig):
    async with connect(rig[0]) as other:
        await other.send('{"type":"hello","v":1,"body":"test"}')
        await Body(other).until("welcome")
        with pytest.raises(ConnectionClosed) as closed:
            await body.ws.recv()
        assert closed.value.rcvd.code == 4001


async def test_a_wrong_version_is_refused(rig):
    async with connect(rig[0]) as ws:
        await ws.send('{"type":"hello","v":99,"body":"test"}')
        with pytest.raises(ConnectionClosed):
            await ws.recv()


async def test_a_foreign_web_page_cannot_connect(rig):
    with pytest.raises(InvalidStatus):
        await connect(rig[0], origin="https://evil.example").__aenter__()


async def test_a_scene_changes_the_face_with_the_words_and_can_be_left(body, rig):
    class Actor(Voice):
        rate, styles = 1000, []

        def speak(self, text, style=""):
            self.styles.append(style)
            yield bytes(200)                                        # a tenth of a second
    companion = rig[3]
    companion.voice = Actor()
    companion.locale["tour"][0] = {"mood": "neutral", "show": "Hi.", "scene": [
        {"mood": "neutral", "say": "Hi."}, {"mood": "smug", "say": "Ich!", "style": "grand", "pause": 0.1}, {"mood": "amused", "say": "Na ja."}]}
    rig[1].brain.start_tour()
    got = await body.until("speech_end")
    order = [m.get("mood") or len(m["pcm"]) for m in got if m["type"] in ("mood", "audio")]
    assert order == ["neutral", "neutral", 200, "smug", 400, "amused", 200] and Actor.styles == ["", "grand", ""]
    assert kinds(got).count("speech") == 1
    asked = next(m for m in got if m["type"] == "ask")
    await press(body, asked, True)
    assert (await body.until("ask"))[-1]["text"] == "L4 ja, R4 nein."


async def test_something_done_is_shown_and_one_button_takes_it_back(body, rig):
    class Noting(Model):
        async def ask(self, text):
            self.heard = self.brain.question
            await self.brain.offer("Notiert: 4711", "Doch nicht", lambda: "Na gut.")
            yield Text("<say>Eins.</say><show>Anders.</show><mood>amused</mood>")
            yield Done({})
    rig[3].session = noting = Noting()
    noting.brain = rig[1].brain
    await body.say("Merk dir 4711")
    got = await body.until("done")
    offer = next(m for m in got if m["type"] == "offer")
    assert {m["text"] for m in got if m["type"] == "show"} == {"Notiert: 4711"} and offer["label"] == "Doch nicht" and noting.heard == "Merk dir 4711"
    press = json.dumps({"type": "confirm", "turn": 1, "id": offer["id"], "yes": False})
    await body.ws.send(press)
    await body.ws.send(press)                                   # only once
    assert (await body.until("show"))[-1]["text"] == "Na gut."
    await body.say("Hallo")
    assert {m["text"] for m in await body.until("done", turn=2) if m["type"] == "show"} == {"Notiert: 4711"}


async def test_a_retired_model_is_said_in_words_that_help(body, rig):
    class Gone(Model):
        async def ask(self, text):
            raise ModelGone("selected model")
            yield
    rig[3].session = Gone()
    await body.say("Hallo")
    got = await body.until("state", state="idle")
    assert next(m for m in got if m["type"] == "hint")["text"] == UI["model"]


async def test_nothing_is_written_over_a_question_that_waits_for_yes(body, rig):
    class Pushy(Model):
        async def ask(self, text):
            asking = asyncio.create_task(self.brain.confirm("Spiel beenden?"))
            await asyncio.sleep(0.05)
            yield Text("<say>Drück ja.</say><show>Nur ein Test, drück Ja.</show><mood>amused</mood>")
            await asking
            yield Done({})
    rig[3].session = pushy = Pushy()
    pushy.brain = rig[1].brain
    await body.say("Hallo")
    asked = (await body.until("ask"))[-1]
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.3):
            await body.until("show")
    await press(body, asked, False, turn=1)
    assert (await body.until("show"))[-1]["text"].startswith("Nur ein Test")


async def test_it_knows_whether_a_foreign_text_came_in(rig):
    brain = rig[1].brain
    assert not brain.has_read()
    brain._used = ["mcp__deck__deck_status"]
    assert not brain.has_read()
    brain._used.append("mcp__deck__look_at_screen")
    assert brain.has_read()


async def test_a_new_colour_is_seen_during_the_answer_and_does_not_end_it(body, rig):
    await body.say("blue")
    got = await body.until("done")
    assert kinds(got).index("settings") < kinds(got).index("show") and "busy" not in kinds(got) and next(m for m in got if m["type"] == "settings")["settings"]["color"] == "blue"
    assert rig[3].choice.color == "blue" and rig[1].changed == {"color": {"before": "red", "now": "blue"}}


async def test_the_developer_mode_records_a_question_from_ear_to_mouth(body, tmp_path):
    from deckotron import trace
    trace.start(tmp_path, on=True)
    try:
        await body.say("Hallo")
        await body.until("done")
    finally:
        trace.switch(False)
    said = [json.loads(line) for line in next((tmp_path / "trace").glob("*.jsonl")).read_text().splitlines()]
    assert [entry["what"] for entry in said] == ["heard", "answer"] and said[0]["text"] == "Hallo" and "<say>" in said[1]["text"] and "first_audio" in said[1]["ms"]


@pytest.mark.parametrize("asks", [True, False])
async def test_talking_over_an_answer_leaves_it_in_the_memory_of_the_brain(body, rig, asks):
    brain, told = rig[1].brain, []

    class Slow(Model):
        async def ask(self, text):
            yield Text("<say>Eins.</say><show>Erst mal so</show>")
            if asks:
                await asyncio.shield(asyncio.create_task(brain.confirm("Wirklich?")))          # asked by a tool, which runs beside the answer
            await asyncio.sleep(30)

        def interrupted(self, text, shown):
            told.append((text, shown))
    rig[3].session = Slow()
    await body.say("Hallo")
    await body.until("ask" if asks else "show")
    await body.ws.send(json.dumps({"type": "press", "turn": 2}))
    await body.until("state", state="listening", turn=2)
    assert told == [("Hallo", "Wirklich?" if asks else "Erst mal so")]
