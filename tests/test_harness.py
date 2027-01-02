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


def chose_without_persona(body):
    """The second try: a tool has to be called, and the persona with its examples in words is not there."""
    return body["tool_choice"] == "required" and body["messages"][0]["content"] != "P" and "just_talk" in [t["function"]["name"] for t in body["tools"]]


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
    assert "vierzig" not in said and "23" not in said and GOOD in said and used == ["mcp__deck__deck_status"] and chose_without_persona(asked[1][0])


@pytest.mark.parametrize("text,known,found", [
    ("Noch 23 %.", "", True), ("Vierzig Minuten noch.", "", True), ("Es sind 74 °C.", "", True), ("Seventy percent.", "", True), ("1:40 h", "", True),
    ("Stell auf 40 fps?", "stell auf 40 bilder", False), ("Ein paar Minuten.", "", False), ("Der Code ist 4711.", "", False), ("Zwei Augen, null Beine.", "", False),
    ("Noch Stunden!", "", False), ("Die Stunden vergehen.", "", False)])
def test_what_counts_as_a_guess(text, known, found):
    assert bool(h.guessed(text, known)) == found


async def test_the_talk_shows_what_was_really_done_and_only_in_short(server, monkeypatch):
    address, script, asked = server
    script += [tool("deck_status"), words(GOOD), words("<say>Gern.</say>"), words("<say>Ja.</say>")]
    session = h.HarnessSession("P", address=address, model="m", reminder=" (R)", notes=lambda: "ZETTEL")
    for question in ("Und jetzt?", "Danke", "Noch da?"):
        await ask(session, question)
    await session.close()
    talk = asked[-1][0]["messages"]
    assert talk[1]["content"] == "Und jetzt?" and talk[-1]["content"] == "ZETTEL\n\nNoch da? (R)"
    assert [m["role"] for m in talk] == ["system", "user", "assistant", "tool", "assistant", "user", "assistant", "user"]
    call, told = talk[2]["tool_calls"][0], talk[3]
    assert call["function"]["name"] == "deck_status" and call["id"] == told["tool_call_id"] != "c1" and len(told["content"]) <= h.SHORT          # not the name it had: that may come again
    assert talk[4]["content"] == GOOD


async def test_a_small_model_sees_the_talk_as_before(server):
    address, script, asked = server
    script += [chosen("deck_status"), words('{"say": "Ja.", "show": "Ja.", "mood": "neutral"}'), chosen("just_talk"), words('{"say": "Ja.", "show": "Ja.", "mood": "neutral"}')]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    for question in ("Und jetzt?", "Danke"):
        await ask(session, question)
    await session.close()
    assert not any("tool_calls" in m for m in asked[-1][0]["messages"])


@pytest.mark.parametrize(("said", "meant"), [({"frame_rate": "40"}, {"frame_rate": 40}), ({"frame_rate": 40, "tdp_watts": "8"}, {"frame_rate": 40, "tdp_watts": 8}),
                                             ({"frame_rate": "unlimited", "tdp_watts": "off"}, {"frame_rate": "unlimited", "tdp_watts": "off"})])
async def test_a_small_model_may_put_a_number_in_quotation_marks(server, said, meant):
    """Else the form leaves it only "unlimited" or "off" once it has opened them."""
    address, script, asked = server
    script += [chosen("change_performance", **said), words('{"say": "Ja.", "show": "Ja.", "mood": "neutral"}')]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    await ask(session, "Stell die Bildrate auf vierzig")
    await session.close()
    [form] = [b["properties"]["arguments"]["properties"] for b in asked[0][0]["response_format"]["json_schema"]["schema"]["anyOf"] if b["properties"]["tool"]["const"] == "change_performance"]

    def fits(value, field):
        return any(value in one.get("enum", [one.get("const")]) if "type" not in one else type(value) is int and one["minimum"] <= value <= one["maximum"] for one in field["anyOf"])
    assert all(fits(value, form[name]) for name, value in said.items())
    assert not any(fits(value, form["frame_rate"]) for value in ("500", 500, "lots", "off"))
    [call] = [m["tool_calls"][0]["function"] for m in asked[1][0]["messages"] if m.get("tool_calls")]
    assert json.loads(call["arguments"]) == meant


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


@pytest.mark.parametrize("code,body,error", [(404, b"", ModelGone), (400, b'{"error": "Model x is not allowed"}', ModelGone), (500, b"oops", BrainError), (429, b"model is busy", h.Busy), (429, b"insufficient_quota", h.NoCredit), (401, b"", h.KeyRefused),
                                             (400, b'{"error": {"type": "invalid_request_error", "message": "Your credit balance is too low to access the API"}}', h.NoCredit), (403, b'{"type": "billing_error"}', h.NoCredit)])
async def test_failures_are_told_apart(server, code, body, error):
    address, script, _ = server
    script += [(code, {}, body)] * (len(h.LESS_THINKING) if code == 400 and error is ModelGone else 1)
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
    assert "gelöscht" not in said and "UNCHANGED" in said and chose_without_persona(asked[1][0])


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
    assert (await ask(session, "Los"))[0] == "<say>Gut.</say>" and chose_without_persona(asked[1][0])
    await session.close()


async def test_noted_is_not_said_in_talk_about_something_else(server):
    address, script, asked = server
    script += [words("<say>Lis Simon Leiter. Klingt wie ein Name.</say><show>Notiert als Name.</show><mood>amused</mood>")]
    session = h.HarnessSession("P", address=address, model="m", unchanged="UNCHANGED")
    said, _ = await ask(session, "Lis Simon Leiter.")
    assert "Notiert" not in said and "UNCHANGED" not in said and said.count("</say>") == 1


@pytest.mark.parametrize("answer", ["<say>Startoption entfernt. Endlich Ruhe.</say>", "<say>Noted. A statue would do.</say>"])
async def test_the_rest_may_be_removed_or_noted_as_a_joke(server, answer):
    address, script, asked = server
    script += [words(answer)]
    assert (await ask(h.HarnessSession("P", address=address, model="m"), "Danke."))[0] == answer and len(asked) == 1


@pytest.mark.parametrize("question,looks", [("Hilfe, das Spiel ist eingefroren.", True), ("Ich glaube, das Spiel hängt.", True), ("Der Bildschirm ist schwarz.", True), ("The game is frozen.", True),
                                            ("Ich hänge hier fest.", False), ("I am stuck.", False), ("Starte das Spiel.", False), ("Mach deine Augen schwarz.", False)])
def test_a_hanging_game_is_looked_at_before_the_model_is_asked(question, looks):
    assert bool(h.HANGS.search(question)) == looks


async def test_an_answer_without_an_end_is_cut_off(server):
    address, script, asked = server
    script += [words("<say>" + "und dann und wann " * 400), words("<say>Gut.</say>")]
    assert (await ask(h.HarnessSession("P", address=address, model="m"), "Los"))[0] == "<say>Gut.</say>" and asked[1][0]["messages"][-1]["content"] == h.STOP


async def test_a_call_without_an_end_is_not_made(server):
    address, script, asked = server
    script += [tool("deck_status", '{"x": "' + "a" * 9000), words("<say>Gut.</say>")]
    assert await ask(h.HarnessSession("P", address=address, model="m"), "Los") == ("<say>Gut.</say>", [])


async def test_if_there_is_nothing_to_do_after_all_it_hears_what_was_wrong(server):
    address, script, asked = server
    script += [words("<say>Notiert.</say>"), tool("just_talk"), words("<say>Klingt gut.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    assert await ask(session, "Lis Simon Leiter.") == ("<say>Klingt gut.</say>", []) and asked[2][0]["messages"][-1]["content"] == h.CLAIMED and "tool_choice" not in asked[2][0]


def chosen(tool, **arguments):
    return words(json.dumps({"tool": tool, "arguments": arguments}))


async def test_a_small_model_decides_first_and_then_talks_without_tools(server):
    address, script, asked = server
    script += [chosen("deck_status"), words(GOOD)]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    assert await ask(session, "Und jetzt?") == (GOOD, ["mcp__deck__deck_status"])
    await session.close()
    choose, talk = asked[0][0], asked[1][0]
    assert choose["response_format"]["type"] == "json_schema" and "P" != choose["messages"][0]["content"] and "tools" not in choose
    assert talk["messages"][0]["content"] == "P" and "tools" not in talk and talk["response_format"]["json_schema"]["schema"]["required"] == ["say", "show", "mood"] and json.loads(talk["messages"][-2]["content"])["battery"]


async def test_a_small_model_may_just_talk(server):
    address, script, asked = server
    script += [chosen("just_talk"), words("<say>Gern.</say>")]
    assert await ask(h.HarnessSession("P", address=address, model="m", decide_first=True), "Danke.") == ("<say>Gern.</say>", []) and len(asked) == 2


@pytest.mark.parametrize("no_grammar", [[(400, {}, b"response_format is not supported")], [words("Ich schaue mal nach.")]])
async def test_without_a_grammar_the_tool_is_asked_for_in_the_usual_way(server, no_grammar):
    address, script, asked = server
    script += [*no_grammar, tool("deck_status"), words(GOOD), tool("just_talk"), words("<say>Gern.</say>")]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    assert await ask(session, "Und jetzt?") == (GOOD, ["mcp__deck__deck_status"]) and chose_without_persona(asked[len(no_grammar)][0])
    assert (await ask(session, "Danke."))[0] == "<say>Gern.</say>" and "response_format" not in asked[-2][0]         # it is not tried again
    assert "thinking" in asked[-1][0]
    await session.close()


async def test_without_a_grammar_a_small_model_is_told_the_tags(server):
    """Its short persona only names say, show and mood: DeepSeek-Flash wrote "say: … show: …", so nothing was spoken (2027-01-02)."""
    address, script, asked = server
    no = (400, {}, b"response_format is not supported")
    script += [no, tool("just_talk"), words("<say>Gern.</say>"), tool("deck_status"), words(GOOD), chosen("just_talk"), no, words("<say>Gern.</say>")]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    for question in ("Danke.", "Und jetzt?"):
        await ask(session, question)
        assert "<say>" in asked[-1][0]["messages"][-1]["content"] and "JSON" not in asked[-1][0]["messages"][-1]["content"]
    await session.close()
    await ask(h.HarnessSession("P", address=address, model="m", decide_first=True), "Danke.")          # only the form of the answer is refused
    assert "<say>" in asked[-1][0]["messages"][-1]["content"] and "JSON" not in asked[-1][0]["messages"][-1]["content"]


async def test_the_next_step_that_a_tool_asks_for_is_taken(server, monkeypatch):
    address, script, asked = server
    script += [chosen("launch_options", name="Hades", action="try_without"), chosen("stop_game"), chosen("just_talk"), words("<say>Zu.</say>")]
    session, used = h.HarnessSession("P", address=address, model="m", decide_first=True), []

    async def use(name, arguments):
        used.append(name)
        return json.dumps({"done": False, "reason": "first close Hades: call stop_game now, then this again"}), ""
    monkeypatch.setattr(session, "_use", use)
    assert (await ask(session, "Repariere das."))[0] == "<say>Zu.</say>" and used == ["launch_options", "stop_game"]


async def test_what_is_written_in_the_fixed_form_arrives_as_everybody_elses(server):
    address, script, asked = server
    script += [chosen("just_talk"), words('{"say": "Zwei. Sätze \\"hier\\".", "show": "Größe \\u00fc <b>", "mood": "smug"}')]
    said, _ = await ask(h.HarnessSession("P", address=address, model="m", decide_first=True), "Hallo.")
    assert said == '<say>Zwei. Sätze "hier".</say><show>Größe ü ‹b></show><mood>smug</mood>'


def test_the_tags_only_ever_grow():
    raw = '{"say": "Ein \\"Wort\\" \\u00fcber\\nzwei.", "show": "58 %", "mood": "amused"}'
    seen = ""
    for n in range(len(raw) + 1):
        now = h.as_tags(raw[:n])
        assert now.startswith(seen)
        seen = now
    assert seen == '<say>Ein "Wort" über\nzwei.</say><show>58 %</show><mood>amused</mood>'


async def test_an_address_without_the_fixed_form_talks_in_tags(server):
    address, script, asked = server
    script += [chosen("just_talk"), (400, {}, b"no"), words("<say>Gern.</say>"), chosen("just_talk"), words("<say>Gut.</say>")]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    assert (await ask(session, "Danke."))[0] == "<say>Gern.</say>" and "JSON" not in str(asked[2][0]["messages"])
    assert (await ask(session, "Gut."))[0] == "<say>Gut.</say>" and "response_format" not in asked[4][0]


async def test_an_empty_answer_does_not_stand_in_the_way_of_the_next(server):
    address, script, asked = server
    script += [chosen("just_talk"), words(""), chosen("just_talk"), words("<say>Da bin ich.</say>")]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    await ask(session, "Eins.")
    assert (await ask(session, "Zwei."))[0] == "<say>Da bin ich.</say>"


async def test_one_choice_that_was_cut_off_does_not_end_the_grammar(server):
    address, script, asked = server
    script += [words('{"tool": "deck_st'), tool("just_talk"), words('{"say": "Ja.", "show": "", "mood": "neutral"}'), chosen("just_talk"), words('{"say": "Gut.", "show": "", "mood": "neutral"}')]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    assert (await ask(session, "Eins."))[0].startswith("<say>Ja.</say>") and (await ask(session, "Zwei."))[0].startswith("<say>Gut.</say>")
    assert all("response_format" in asked[n][0] for n in (0, 2, 3, 4)) and "response_format" not in asked[1][0]


async def test_a_wrong_title_gets_a_second_chance_with_the_real_reason(server, monkeypatch):
    address, script, asked = server
    script += [chosen("start_game", name="Moonlihter"), chosen("start_game", name="Moonlighter"), words('{"say": "Läuft.", "show": "", "mood": "smug"}')]
    session, used = h.HarnessSession("P", address=address, model="m", decide_first=True), []

    async def use(name, arguments):
        used.append(json.loads(arguments)["name"])
        return json.dumps({"done": True} if used[-1] == "Moonlighter" else {"done": False, "reason": "no installed game is called 'Moonlihter'; closest: Moonlighter"}), ""
    monkeypatch.setattr(session, "_use", use)
    await ask(session, "Starte Moonlighter.")
    assert used == ["Moonlihter", "Moonlighter"] and "closest: Moonlighter" in str(asked[1][0]["messages"])


def test_only_installed_titles_can_be_chosen():
    names = {b["properties"]["tool"]["const"]: b["properties"]["arguments"].get("properties", {}) for b in h.with_titles(h.GRAMMAR, ["Hades", "Celeste"])["anyOf"]}
    assert names["start_game"]["name"]["enum"] == names["game_trouble"]["name"]["enum"] == names["show_place"]["game"]["enum"] == ["Celeste", "Hades"]
    assert "enum" not in names["decky_plugin"]["name"] and h.with_titles(h.GRAMMAR, []) is h.GRAMMAR


async def test_an_address_that_does_not_know_the_settings_is_asked_without_them_from_then_on(server):
    address, script, asked = server
    script += [(400, {}, b"unknown parameter: top_k"), chosen("just_talk"), words("<say>Gern.</say>"), chosen("just_talk"), words("<say>Gern.</say>")]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True, settings={"top_k": 20})
    assert (await ask(session, "Danke."))[0] == (await ask(session, "Danke."))[0] == "<say>Gern.</say>"
    assert ["top_k" in a[0] for a in asked] == [True, False, False, False, False]
    assert all("response_format" in asked[i][0] for i in (0, 1, 3))          # choosing goes on by grammar: the settings were to blame, not the grammar


async def test_settings_that_were_not_to_blame_are_kept(server):
    address, script, asked = server
    no = (400, {}, b"response_format is not supported")
    script += [no, no, tool("just_talk"), words("<say>Gern.</say>")]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True, settings={"top_k": 20})
    assert (await ask(session, "Danke."))[0] == "<say>Gern.</say>"
    assert "top_k" in asked[-1][0] and "response_format" not in asked[-1][0]


def test_which_numbers_are_misread():
    told = '{"percent": 58, "remaining": "1 h 40 min", "draw_watts": 14.5, "temperature_celsius": 74}'
    assert h.misread("47 Grad", told) and h.misread("85 %", told)
    assert not any(h.misread(text, told) for text in ("74 Grad", "58 %", "1:40 h", "14,5 Watt", "rund 15 Watt", "Schritt 3", "viel zu warm"))


async def test_a_number_that_no_tool_reported_is_not_heard_from_a_small_model(server):
    address, script, asked = server
    script += [words('{"say": "Es sind 47 Grad.", "show": "47 Grad", "mood": "neutral"}'), words('{"say": "Es sind 74 Grad.", "show": "74 Grad", "mood": "neutral"}')]
    session = h.HarnessSession("P", address=address, model="m", decide_first=True)
    said, _ = await ask(session, "Wie warm ist es?")
    await session.close()
    assert "74 Grad" in said and "47" not in said and h.FIGURE in json.dumps(asked[1][0]["messages"], ensure_ascii=False)


async def test_what_was_interrupted_belongs_to_the_talk(server):
    address, script, asked = server
    script += [words("<say>Gut.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    session.interrupted("Mach das Spiel zu.", "TOJIBO reagiert nicht. Mit Gewalt beenden?")
    await ask(session, "Nein, es ist schon zu.")
    talk = asked[0][0]["messages"]
    assert [m["role"] for m in talk[1:]] == ["user", "assistant", "user"] and talk[1]["content"] == "Mach das Spiel zu." and "Mit Gewalt beenden?" in talk[2]["content"]


@pytest.mark.parametrize("question", ["Verschieb dich nach links unten.", "Und verschieb dich nach unten in die Mitte.", "Kannst du dich mal nach rechts oben schieben?", "Stell dich in die Ecke.", "Geh nach oben links.",
                                      "Kannst du nach oben rechts gehen?", "Du bist im Weg, geh nach unten.", "Nach links unten bitte.", "Und jetzt nach rechts.", "Ab in die Ecke mit dir.", "Move yourself to the top left.", "Could you put your eyes in the bottom right corner?"])
async def test_it_never_says_that_it_has_moved_without_moving(server, question):
    address, script, asked = server
    script += [words("<say>Bin schon unten links.</say><show>Unten links.</show>"), tool("change_yourself", '{"place_on_the_screen": "bottom-left"}'), words("<say>Fertig.</say>")]
    session = h.HarnessSession("P", address=address, model="m")
    assert await ask(session, question) == ("<say>Fertig.</say>", ["mcp__deck__change_yourself"])
    await session.close()


@pytest.mark.parametrize("question", ["Was ist das da oben links?", "Wo muss ich links hin?", "Danke dir.", "Der Schalter ist unten rechts."])
def test_talk_about_a_corner_is_no_wish_to_move(question):
    assert not h._PLACE.search(question)


async def test_a_deed_that_was_told_and_then_written_as_text_is_done_after_all(server):
    address, script, asked = server
    told = "<say>Wird gemacht, Chef.</say><show>Erledigt.</show><mood>smug</mood>"
    script += [words(told + '<invoke name="change_yourself">'), tool("change_yourself", '{"eye_color": "red"}')]
    session = h.HarnessSession("P", address=address, model="m")
    said, tools = await ask(session, "Und jetzt das andere.")
    assert said.startswith(told) and said.count("<say>") == 1 and tools == ["mcp__deck__change_yourself"] and chose_without_persona(asked[1][0])
    await session.close()


@pytest.mark.parametrize("question,answer", [("Was ist das da links?", "<say>Eine Truhe, vermute ich.</say>"), ("Muss ich hier nach rechts?", "<say>Ich bin ratlos.</say>"), ("Was steht da rechts?", "<say>Da steht unten rechts Ausgang.</say>")])
async def test_corners_of_a_game_may_be_talked_about(server, question, answer):
    address, script, asked = server
    script.append(words(answer))
    session = h.HarnessSession("P", address=address, model="m")
    assert await ask(session, question) == (answer, [])


async def test_a_joke_with_a_false_note_in_it_does_not_talk_about_notes(server):
    address, script, asked = server
    script.append(words("<say>Treffen sich zwei Akkus. Der eine ist geladen.</say><show>Notiert: Code 4711.</show><mood>amused</mood>"))
    session = h.HarnessSession("P", address=address, model="m", unchanged="UNVERÄNDERT")
    said, _ = await ask(session, "Erzähl mir einen Witz.")
    assert "geladen." in said and "UNVERÄNDERT" not in said and "4711" not in said
