"""Claude through Anthropic's API, against a server that speaks the Messages API and plays a script. The forms are those of Anthropic's documentation."""
import http.server
import json
import threading

import pytest

from deckotron import harness as h
from deckotron.claude_api import ClaudeApiSession, Declined, translated
from deckotron.claude_session import BrainError, Done, Text, ToolUse

GOOD = "<say>Achtundfünfzig Prozent. Reicht.</say><show>58 %</show><mood>neutral</mood>"
USED = {"input_tokens": 100, "cache_read_input_tokens": 6000, "output_tokens": 1}


def stream(*blocks, stop="end_turn"):
    events = [{"type": "message_start", "message": {"usage": USED}}, {"type": "ping"}]
    for at, block in enumerate(blocks):
        kind = block["type"]
        empty = {"text": {"text": ""}, "thinking": {"thinking": "", "signature": ""}, "tool_use": {"id": block.get("id"), "name": block.get("name"), "input": {}}}[kind]
        events.append({"type": "content_block_start", "index": at, "content_block": {"type": kind} | empty})
        for delta in {"text": lambda: [{"type": "text_delta", "text": block["text"][i:i + 7]} for i in range(0, len(block["text"]), 7)],
                      "thinking": lambda: [{"type": "thinking_delta", "thinking": block["thinking"]}, {"type": "signature_delta", "signature": block["signature"]}],
                      "tool_use": lambda: [{"type": "input_json_delta", "partial_json": part} for part in (json.dumps(block["input"])[:3], json.dumps(block["input"])[3:])]}[kind]():
            events.append({"type": "content_block_delta", "index": at, "delta": delta})
        events.append({"type": "content_block_stop", "index": at})
    return [*events, {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 20}}, {"type": "message_stop"}]


def words(text):
    return {"type": "text", "text": text}


THOUGHT = {"type": "thinking", "thinking": "", "signature": "abc"}
LOOK = {"type": "tool_use", "id": "toolu_1", "name": "deck_status", "input": {}}


@pytest.fixture
def server():
    script, asked = [], []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append((json.loads(self.rfile.read(int(self.headers["Content-Length"]))), dict(self.headers), self.path))
            step = script.pop(0)
            code, events = step if isinstance(step, tuple) else (200, step)
            self.send_response(code)
            self.end_headers()
            self.wfile.write(events if isinstance(events, bytes) else "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())

        def log_message(self, *_):
            pass
    http_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{http_server.server_port}/v1", script, asked
    http_server.shutdown()


async def ask(session, question):
    events = [e async for e in session.ask(question)]
    assert isinstance(events[-1], Done)
    return "".join(e.text for e in events if isinstance(e, Text)), [e.name for e in events if isinstance(e, ToolUse)], events[-1].usage


async def test_it_looks_and_then_answers_and_its_thoughts_go_back_unchanged(server, tmp_path):
    address, script, asked = server
    (tmp_path / "key").write_text("geheim\n")
    script += [stream(THOUGHT, LOOK, stop="tool_use"), stream(words(GOOD))]
    session = ClaudeApiSession("P", address=address, model="m", key_file=tmp_path / "key")
    text, tools, used = await ask(session, "Und jetzt?")
    await session.close()
    assert (text, tools) == (GOOD, ["mcp__deck__deck_status"])
    first, headers, path = asked[0]
    headers = {name.lower(): value for name, value in headers.items()}
    assert path == "/v1/messages" and headers["x-api-key"] == "geheim" and headers["anthropic-version"] and "authorization" not in headers
    assert first["system"][0]["text"] == "P" and first["system"][0]["cache_control"]["type"] == "ephemeral" and first["messages"] == [{"role": "user", "content": [words("Und jetzt?")]}]
    assert {"name", "description", "input_schema"} == set(first["tools"][0]) and first["tool_choice"] == {"type": "auto"} and first["output_config"] == {"effort": "low"}
    second = asked[1][0]
    assert (second["system"], second["tools"], second["messages"][0]) == (first["system"], first["tools"], first["messages"][0])          # else the thoughts are refused
    assert second["messages"][1] == {"role": "assistant", "content": [THOUGHT, LOOK]}
    result = second["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1" and json.loads(result["content"])["battery"]
    assert (used["input_tokens"], used["cache_read_input_tokens"], used["output_tokens"]) == (200, 12000, 40)           # both rounds are paid for


async def test_in_the_last_round_the_tools_stay_but_may_not_be_used(server):
    address, script, asked = server
    script += [stream(LOOK | {"id": f"toolu_{i}"}, stop="tool_use") for i in range(h.ROUNDS - 1)] + [stream(words(GOOD))]
    session = ClaudeApiSession("P", address=address, model="m")
    assert (await ask(session, "Und jetzt?"))[0] == GOOD
    await session.close()
    assert asked[-1][0]["tool_choice"] == {"type": "none"} and asked[-1][0]["tools"] == asked[0][0]["tools"]


async def test_a_guess_is_sent_back_and_forcing_a_tool_is_dropped_where_it_is_not_known(server):
    address, script, asked = server
    no = (400, b'{"type": "error", "error": {"type": "invalid_request_error", "message": "tool_choice is not supported for this model"}}')
    script += [stream(words("<say>Noch vierzig Minuten.</say>")), no, stream(THOUGHT, LOOK, stop="tool_use"), stream(words(GOOD))]
    session = ClaudeApiSession("P", address=address, model="m")
    assert (await ask(session, "Und jetzt?"))[0] == GOOD
    await session.close()
    assert [a[0]["tool_choice"]["type"] for a in asked] == ["auto", "any", "auto", "auto"]
    assert THOUGHT not in asked[-1][0]["messages"][1]["content"]        # thought under another instruction


async def test_the_talk_is_remembered_and_an_empty_answer_does_not_break_it(server):
    address, script, asked = server
    script += [stream(words("")), stream(words("<say>Ja.</say>"))]
    session = ClaudeApiSession("P", address=address, model="m")
    await ask(session, "Eins")
    await ask(session, "Zwei")
    assert [m["role"] for m in asked[1][0]["messages"]] == ["user", "assistant", "user"] and all(b.get("text") for m in asked[1][0]["messages"] for b in m["content"])


def test_pictures_and_results_in_the_order_that_is_asked_for():
    calls = [{"id": i, "type": "function", "function": {"name": "look_at_screen", "arguments": "{}"}} for i in ("a", "b")]
    talk = [{"role": "user", "content": "Hilf"}, {"role": "assistant", "content": "Moment.", "tool_calls": calls}, {"role": "tool", "tool_call_id": "a", "content": "1"},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}]}, {"role": "tool", "tool_call_id": "b", "content": "2"}]
    out = translated(talk, {})
    assert [m["role"] for m in out] == ["user", "assistant", "user"] and [b["type"] for b in out[1]["content"]] == ["text", "tool_use", "tool_use"]
    assert [b["type"] for b in out[2]["content"]] == ["tool_result", "tool_result", "image"] and out[2]["content"][2]["source"] == {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}


@pytest.mark.parametrize("answer,error", [((401, b"{}"), h.KeyRefused), ((402, b"{}"), h.NoCredit), ((429, b"{}"), h.Busy), ((529, b"{}"), h.Busy), ((404, b"model"), h.ModelGone), ((500, b"{}"), BrainError),
                                          (stream(words("Ich"), stop="refusal"), Declined), ([{"type": "error", "error": {"type": "overloaded_error"}}], h.Busy)])
async def test_what_went_wrong_is_said_in_words_that_help(server, answer, error):
    from deckotron.companion import LOCALES
    address, script, _ = server
    script.append(answer)
    with pytest.raises(error) as why:
        await ask(ClaudeApiSession("P", address=address, model="m"), "Hi")
    assert type(why.value) is error and all(locale["ui"][error.hint] for locale in LOCALES.values())


async def test_a_refusal_about_something_else_does_not_change_how_much_it_thinks(server):
    address, script, asked = server
    script += [(400, b'{"error": {"type": "invalid_request_error", "message": "messages: too long"}}'), stream(words("<say>Ja.</say>")),
               (400, b'{"error": {"message": "This model does not support the effort parameter."}}'), stream(words("<say>Ja.</say>")), stream(words("<say>Ja.</say>"))]
    session = ClaudeApiSession("P", address=address, model="m")
    with pytest.raises(BrainError):
        await ask(session, "Eins")
    for question in ("Zwei", "Drei", "Vier"):
        await ask(session, question)
    assert ["output_config" in a[0] for a in asked] == [True, True, True, False, False]
