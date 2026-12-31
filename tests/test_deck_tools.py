"""Tool contract over the real stdio transport."""
import json
import subprocess
import sys


def rpc(*messages):
    raw = "".join((m if isinstance(m, str) else json.dumps({"jsonrpc": "2.0", **m})) + "\n" for m in messages)
    done = subprocess.run([sys.executable, "-m", "deckotron.deck_tools"], input=raw, capture_output=True, text=True, timeout=10, check=True)
    return [json.loads(line) for line in done.stdout.splitlines()]


def test_handshake_and_tool_list():
    init, tools = rpc({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                      {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert [t["name"] for t in tools["result"]["tools"]] == ["deck_status", "change_performance", "start_game", "stop_game", "show_place", "decky_plugin", "change_yourself", "storage_report", "game_trouble", "launch_options", "look_at_screen", "start_tour", "remember", "forget", "undo_last_change"]
    assert tools["result"]["tools"][0]["annotations"]["readOnlyHint"] is True
    assert {t["name"] for t in tools["result"]["tools"] if t["annotations"]["readOnlyHint"]} == {"deck_status", "storage_report", "start_tour", "game_trouble", "look_at_screen"}


def test_deck_status_returns_the_facts_the_persona_promises():
    [reply] = rpc({"id": 1, "method": "tools/call", "params": {"name": "deck_status", "arguments": {}}})
    facts = json.loads(reply["result"]["content"][0]["text"])
    assert facts["source"] == "fixture"
    assert {"battery", "temperature_celsius", "display", "storage_free_gb", "running_game", "installed_games"} <= facts.keys()


def test_unknown_tool_method_and_garbage_are_errors_and_the_server_survives():
    replies = rpc({"id": 1, "method": "tools/call", "params": {"name": "Bash"}}, {"id": 2, "method": "nope"},
                  "garbage", {"id": 3, "method": "ping"})
    assert [("error" in r) for r in replies] == [True, True, True, False]


def test_changing_without_a_brain_changes_nothing_and_says_so():
    [reply] = rpc({"id": 1, "method": "tools/call", "params": {"name": "change_performance", "arguments": {"frame_rate": 40}}})
    assert json.loads(reply["result"]["content"][0]["text"])["done"] is False


def test_a_picture_reaches_the_model_as_a_picture(monkeypatch):
    from deckotron import deck_tools
    monkeypatch.setattr(deck_tools, "ask_hub", lambda request: {"done": True, "game": "Hades", "image": "cGlj", "type": "image/jpeg"})
    content = deck_tools.answer({"id": 1, "method": "tools/call", "params": {"name": "look_at_screen"}})["result"]["content"]
    assert content[0] == {"type": "image", "data": "cGlj", "mimeType": "image/jpeg"}
    assert json.loads(content[1]["text"]) == {"done": True, "game": "Hades"}


def test_every_setting_that_may_be_changed_by_voice_has_a_name_that_leads_back_to_it(monkeypatch):
    from deckotron import deck_tools
    offered = next(t for t in deck_tools.TOOLS if t["name"] == "change_yourself")["inputSchema"]["properties"]
    told = []
    monkeypatch.setattr(deck_tools, "ask_hub", lambda request, **_: told.append(request) or {})
    deck_tools.call("change_yourself", {name: values["enum"][0] for name, values in offered.items()} | {"look": "yes"})
    assert set(told[0]) == {"do", *deck_tools.BY_VOICE} and "eyes" not in offered
