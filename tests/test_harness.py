"""The brain that is not Claude Code, against a server that plays a script."""
import http.server
import json
import threading

import pytest

from deckotron import harness as h
from deckotron.claude_session import BrainError, Done, ModelGone, Text, ToolUse

GOOD = "<say>Achtundfünfzig Prozent. Reicht.</say><show>58 %</show><mood>neutral</mood>"


def words(text):
    return [{"content": text[i:i + 7]} for i in range(0, len(text), 7)]


def tool(name, arguments="{}"):
    return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": name, "arguments": arguments[:3]}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": arguments[3:]}}]}]


@pytest.fixture
def server():
    script, asked = [], []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append((json.loads(self.rfile.read(int(self.headers["Content-Length"]))), dict(self.headers)))
            step = script.pop(0)
            if isinstance(step, tuple):
                self.send_response(step[0])
                for name, value in step[1].items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(step[2])
                return
            self.send_response(200)
            self.end_headers()
            for delta in step:
                self.wfile.write(f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *_):
            pass
    http_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http_server.server_port}/v1", script, asked
    http_server.shutdown()


async def ask(session, question):
    events = [e async for e in session.ask(question)]
    assert isinstance(events[-1], Done)
    return "".join(e.text for e in events if isinstance(e, Text)), [e.name for e in events if isinstance(e, ToolUse)]


async def test_it_looks_and_then_answers(server):
    address, script, asked = server
    script += [tool("deck_status"), words(GOOD)]
    session = h.HarnessSession("P", address=address, model="m")
    assert await ask(session, "Und jetzt?") == (GOOD, ["mcp__deck__deck_status"])
    await session.close()
    told = asked[1][0]["messages"][-1]
    assert told["role"] == "tool" and json.loads(told["content"])["battery"] and told["tool_call_id"] == "c1"


async def test_a_guessed_value_is_never_heard_and_it_is_sent_to_look(server):
    address, script, asked = server
    script += [words("<say>Noch vierzig Minuten.</say><show>23 %, 0:40 h</show><mood>smug</mood>"), tool("deck_status"), words(GOOD)]
    session = h.HarnessSession("P", address=address, model="m")
    said, used = await ask(session, "Und jetzt?")
    await session.close()
    assert "vierzig" not in said and "23" not in said and GOOD in said and used == ["mcp__deck__deck_status"] and asked[1][0]["messages"][-1]["content"] == h.LOOK


@pytest.mark.parametrize("text,known,found", [
    ("Noch 23 %.", "", True), ("Vierzig Minuten noch.", "", True), ("Es sind 74 °C.", "", True), ("Seventy percent.", "", True), ("1:40 h", "", True),
    ("Stell auf 40 fps?", "stell auf 40 bilder", False), ("Ein paar Minuten.", "", False), ("Der Code ist 4711.", "", False), ("Zwei Augen, null Beine.", "", False),
    ("Noch Stunden!", "", False), ("Die Stunden vergehen.", "", False)])
def test_what_counts_as_a_guess(text, known, found):
    assert bool(h.guessed(text, known)) == found


async def test_it_remembers_the_talk_but_not_what_tools_said(server):
    address, script, asked = server
    script += [tool("deck_status"), words(GOOD), words("<say>Ja.</say>")]
    session = h.HarnessSession("P", address=address, model="m", reminder=" (R)", notes=lambda: "ZETTEL")
    await ask(session, "Und jetzt?")
    await ask(session, "Sicher?")
    await session.close()
    last = asked[-1][0]["messages"]
    assert [m["role"] for m in last] == ["system", "user", "assistant", "user"] and last[1]["content"] == "Und jetzt?" and last[3]["content"] == "ZETTEL\n\nSicher? (R)"


async def test_only_our_tools_and_only_so_many_rounds(server):
    address, script, asked = server
    script += [tool("bash", '{"command": "rm"}'), tool("deck_status", "{broken"), *[tool("deck_status")] * (h.ROUNDS - 3), words("<say>Gut.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    assert (await ask(session, "Los"))[0] == "<say>Gut.</say>"
    await session.close()
    assert "no tool 'bash'" in asked[1][0]["messages"][-1]["content"] and "not JSON" in asked[2][0]["messages"][-1]["content"]
    assert "tools" in asked[0][0] and "tools" not in asked[-1][0]


async def test_thoughts_are_not_spoken(server):
    address, script, _ = server
    script += [[{"reasoning": "hm"}, {"content": "<think>"}, {"content": "58 % vielleicht."}, {"content": "</think><say>Hallo."}, {"content": "</say>"}]]
    session = h.HarnessSession("P", address=address, model="m")
    assert (await ask(session, "Hi"))[0] == "<say>Hallo.</say>"


async def test_the_key_goes_only_to_the_chosen_address(server, tmp_path):
    address, script, asked = server
    (tmp_path / "key").write_text("geheim\n")
    script += [words("<say>Ja.</say>"), (302, {"Location": address + "/elsewhere"}, b"")]
    session = h.HarnessSession("P", address=address, model="m", key_file=tmp_path / "key")
    await ask(session, "Hi")
    assert asked[0][1]["Authorization"] == "Bearer geheim"
    with pytest.raises(BrainError) as no:
        await ask(session, "Hi")
    assert len(asked) == 2 and "geheim" not in str(no.value)


@pytest.mark.parametrize("code,body,error", [(404, b"", ModelGone), (400, b'{"error": "Model x is not allowed"}', ModelGone), (500, b"oops", BrainError), (429, b"model is busy", BrainError)])
async def test_failures_are_told_apart(server, code, body, error):
    address, script, _ = server
    script += [(code, {}, body)] * (len(h.LESS_THINKING) if code == 400 else 1)
    with pytest.raises(error) as why:
        await ask(h.HarnessSession("P", address=address, model="m"), "Hi")
    assert type(why.value) is error


@pytest.mark.parametrize("address,ok", [("https://api.example.com/v1", True), ("http://10.0.0.5:8080/v1", True), ("http://100.81.1.2:8080", True), ("http://localhost:1234", True),
                                        ("http://mac.local:1235", True), ("http://api.example.com/v1", False), ("http://8.8.8.8/v1", False), ("ftp://10.0.0.5", False), ("", False)])
def test_nothing_goes_over_the_internet_in_the_open(address, ok):
    assert h.allowed(address) is ok


async def test_foreign_characters_are_not_spoken(server):
    address, script, asked = server
    script += [tool("deck_status"), words("<say>Nochn\u4e00\u4e8chalb Stunden.</say><show>58 %</show>"), words(GOOD)]
    session = h.HarnessSession("P", address=address, model="m")
    said, _ = await ask(session, "Und jetzt?")
    await session.close()
    assert not h.FOREIGN.search(said) and GOOD in said and asked[2][0]["messages"][-1]["content"] == h.AGAIN


@pytest.mark.parametrize("question", ["Wo finde ich den Nachtmodus?", "Kannst du deine Augenfarbe auf Rot stellen?", "Mach mal lauter.", "Geh nach oben links.", "Where is night mode?", "Warum startet Hades nicht?", "Why won't it start?"])
async def test_what_only_a_tool_knows_is_never_answered_without_one(server, question):
    address, script, asked = server
    script += [words("<say>Nichts läuft.</say><show>Kein Spiel.</show>"), *[words("<say>Wirklich nichts.</say>")] * h.BACK]
    session = h.HarnessSession("P", address=address, model="m", unknown="Keine Ahnung.")
    said, _ = await ask(session, question)
    assert "ichts" not in said and "Keine Ahnung." in said


@pytest.mark.parametrize("question", ["Magst du mich?", "Danke.", "Erzähl mir einen Witz.", "Merk dir den Code 4711.", "Stell auf 40 Bilder."])
def test_the_rest_may_be_answered_at_once(question):
    assert not h.ABOUT_THE_DECK.search(question) and not h.STATE.search(question)


async def test_a_server_that_is_off_is_no_reason_not_to_wake_up():
    session = h.HarnessSession("P", address="http://127.0.0.1:9/v1", model="m")
    await session.warm("Wach?")
    with pytest.raises(h.Unreached):
        await ask(session, "Hallo")


async def test_it_asks_for_less_thinking_in_words_the_address_accepts_and_remembers_them(server):
    address, script, asked = server
    script += [(400, {}, b"unknown parameter: thinking"), words("<say>Ja.</say>"), words("<say>Nein.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    assert (await ask(session, "Hi"))[0] == "<say>Ja.</say>" and (await ask(session, "Hi"))[0] == "<say>Nein.</say>"
    assert ["thinking" in a[0] for a in asked] == [True, False, False] and asked[-1][0]["reasoning_effort"] == "low"


@pytest.mark.parametrize("question", ["Wie voll ist der Akku?", "Welches Spiel läuft?", "Wie warm ist es?", "Is it too hot?", "How much space is left?", "Wie spät ist es?"])
async def test_the_state_of_the_deck_is_looked_up_before_the_model_is_asked(server, question):
    address, script, asked = server
    script += [words(GOOD)]
    session = h.HarnessSession("P", address=address, model="m")
    assert await ask(session, question) == (GOOD, ["mcp__deck__deck_status"])
    await session.close()
    call, told = asked[0][0]["messages"][-2:]
    assert len(asked) == 1 and call["tool_calls"][0]["id"] == told["tool_call_id"] and json.loads(told["content"])["battery"]
    assert "installed_games" not in told["content"]


DELETED = "<say>Beide Codes gelöscht, der Zettel ist leer.</say><show>Keine Notizen mehr.</show><mood>smug</mood>"


@pytest.mark.parametrize("text,done,wrong", [
    (DELETED, set(), True), (DELETED, {"forget"}, False), (DELETED, {"remember"}, True), ("<say>Notiert: Der Zeiger steht auf Optionen.</say>", set(), True),
    ("<say>Alle drei weg.</say>", set(), True), ("<say>Der Rabatt steht jetzt auch auf dem Zettel.</say>", set(), True), ("<say>Ich merke mir nur, was du diktierst.</say>", set(), False), ("<say>Noted.</say>", set(), True), ("<say>Merke ich mir.</say>", set(), True), ("<say>Das habe ich nicht gelöscht.</say>", set(), False),
    ("<say>Steht schon auf dem Zettel.</say>", set(), False), ("<say>I have not deleted it.</say>", set(), False)])
def test_what_counts_as_a_claim(text, done, wrong):
    assert h.claimed(text, done) == wrong


@pytest.mark.parametrize("said,meant", [("Merkt ihr, was ich gerade ausgewählt habe?", "Merk dir, was ich gerade ausgewählt habe."),
                                        ("Okay, merkt ihr den Code 4711?", "Okay, merk dir den Code 4711."), ("Wie warm ist es?", "Wie warm ist es?")])
def test_what_recognition_makes_of_remember(said, meant):
    assert h.understood(said) == meant


async def test_deleted_is_only_said_when_it_was(server):
    address, script, asked = server
    script += [words(DELETED)] * (h.BACK + 1)
    session = h.HarnessSession("P", address=address, model="m", unchanged="UNCHANGED")
    said, _ = await ask(session, "Die anderen Codes darfst du auch löschen.")
    assert "gelöscht" not in said and "UNCHANGED" in said and asked[1][0]["messages"][-1]["content"] == h.CLAIMED


async def test_a_follow_up_about_notes_is_judged_too(server):
    address, script, _ = server
    script += [words("<say>Welche denn?</say>"), words(DELETED), words("<say>Sag mir die Nummern.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    await ask(session, "Lösch die Codes.")
    assert (await ask(session, "Alle beide."))[0] == "<say>Sag mir die Nummern.</say>"


async def test_what_was_noted_before_may_be_told(server):
    address, script, asked = server
    script += [words("<say>Notiert habe ich den Code.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    assert (await ask(session, "Was hast du dir notiert?"))[0] == "<say>Notiert habe ich den Code.</say>" and len(asked) == 1


async def test_a_tool_call_written_as_text_is_not_shown(server):
    address, script, asked = server
    script += [words('<forget">\n<invoke name="forget">\n<parameter name="ids">[1]</parameter>\n</invoke>\n</forget>'), tool("deck_status"), words("<say>Gut.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    assert (await ask(session, "Los"))[0] == "<say>Gut.</say>" and asked[1][0]["messages"][-1]["content"] == h.AS_TEXT
    await session.close()


async def test_noted_is_not_said_in_talk_about_something_else(server):
    address, script, asked = server
    script += [words("<say>Lis Simon Leiter. Klingt wie ein Name.</say><show>Notiert als Name.</show><mood>amused</mood>")]
    session = h.HarnessSession("P", address=address, model="m", unchanged="UNCHANGED")
    said, _ = await ask(session, "Lis Simon Leiter.")
    assert "Notiert" not in said and "UNCHANGED" in said and said.count("</say>") == 1


@pytest.mark.parametrize("answer", ["<say>Startoption entfernt. Endlich Ruhe.</say>", "<say>Noted. A statue would do.</say>"])
async def test_the_rest_may_be_removed_or_noted_as_a_joke(server, answer):
    address, script, asked = server
    script += [words(answer)]
    assert (await ask(h.HarnessSession("P", address=address, model="m"), "Danke."))[0] == answer and len(asked) == 1


@pytest.mark.parametrize("question,looks", [("Hilfe, das Spiel ist eingefroren.", True), ("Ich glaube, das Spiel hängt.", True), ("Der Bildschirm ist schwarz.", True), ("The game is frozen.", True),
                                            ("Ich hänge hier fest.", False), ("I am stuck.", False), ("Starte das Spiel.", False), ("Mach deine Augen schwarz.", False)])
def test_a_hanging_game_is_looked_at_before_the_model_is_asked(question, looks):
    assert bool(h.HANGS.search(question)) == looks
