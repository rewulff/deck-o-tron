#!/usr/bin/env python3
"""MCP server (stdio) with the companion's tools. Standard library only.

Usage: deck_tools.py [--self-test] [--source auto|deck|fixture]

``deck_status``, ``storage_report`` and ``game_trouble`` only read: on a Steam Deck the facts of this Deck, elsewhere canned data from deck_fixture.json.
All other tools hand the wish to the brain (mate.py), which asks the user first; this program changes nothing itself.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # started as a file, not as a module

from deckotron import lookup  # noqa: E402
from deckotron.companion import BY_VOICE, OPTIONS  # noqa: E402
from deckotron.deck import status, trouble  # noqa: E402
from deckotron.mate import FRAME_RATES, GUIDE, WATTS, Refused, ask_hub, find_game  # noqa: E402

FIXTURE = Path(__file__).with_name("deck_fixture.json")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
# Names that say what they are: asked for blue eyes, a small model set "eyes" as well, which is how long they stay.
SAID = {"color": "eye_color", "bubble": "seconds_the_bubble_stays", "eyes": "seconds_the_eyes_stay_visible", "battery": "battery_alert_at_percent", "position": "place_on_the_screen"}
MEANT = {said: name for name, said in SAID.items()}
TOOLS = [{
    "name": "deck_status",
    "description": "Current facts about the Steam Deck: battery and remaining time, power draw, temperature, "
                   "refresh rate, frame rate and power limits, free storage, running game, installed games. "
                   "One call returns everything; call it once per question at most.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}, {
    "name": "change_performance",
    "description": "Change frame rate and/or power limit for the running game only. The user is asked on screen and confirms with a "
                   "button, so call it as soon as they want it, without asking yourself. The result says whether it happened. Lower values "
                   "give more battery life: 40 is a good compromise, 30 saves most. A frame rate also sets the display's refresh rate.",
    "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
        "frame_rate": {"description": "frames per second, or 'unlimited'",
                       "anyOf": [{"type": "integer", "minimum": FRAME_RATES[0], "maximum": FRAME_RATES[-1]}, {"const": "unlimited"}]},
        "tdp_watts": {"description": "power limit of the processor in watts, or 'off'",
                      "anyOf": [{"type": "integer", "minimum": WATTS[0], "maximum": WATTS[-1]}, {"const": "off"}]}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "start_game",
    "description": "Start an installed game. The user confirms it with a button, so call it at once and do not ask yourself. Use the exact "
                   "title from the list of installed games; if two are similar, such as a first and a second part, take the one that was said.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["name"], "properties": {"name": {"type": "string"}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "stop_game",
    "description": "Close, quit or turn off the game that is running now. Only if the user clearly wants to quit it. They confirm it with a button and are "
                   "warned about unsaved progress, so call it at once and do not ask yourself.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
}, {
    "name": "show_place",
    "description": "Where a setting, page or button combination is on the Steam Deck, from a checked guide. Call it for every question of "
                   "where something is or how to get there, and when the user wants a page opened. They read the way on screen and can "
                   "open the page with a button. Never tell a way from memory. If no topic fits, do not call it and say you are not sure.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["topic"],
                    "properties": {
        "topic": {"type": "string", "enum": list(GUIDE)},
        "game": {"type": "string", "description": "title of the game, only for topics that begin with game_"}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "decky_plugin",
    "description": "The Decky plugins (add-ons) the user has installed, such as PowerTools for processor cores and clock speeds. Without a name: the list. "
                   "Call it when a setting is asked for that show_place does not know, or a plugin or Decky is mentioned. With the name from the "
                   "list: opens the page of that plugin; the user confirms it with a button, so do not ask yourself. 'Deck-o-Tron' is your own menu. Speech recognition garbles names: go by "
                   "what is meant ('CPU course' is about CPU cores), and if one plugin fits, open it instead of asking.",
    "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
        "name": {"type": "string"}, "remedy": {"type": "string", "enum": ["disable_vkbasalt"], "description": "only if try_next of game_trouble names it: then the bubble shows the steps"}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "change_yourself",
    "description": "Change your own looks and volume, at once and without a question, when the user asks for it: color of the eyes (blue is an ice blue), position "
                   "on the screen, volume of your voice in percent or 'louder'/'quieter', seconds the bubble "
                   "and the eyes stay, percent of battery at which you speak up. Only what was asked for. Not the volume or brightness of the Deck. "
                   "You speak German and English: the language, like the talk button and whether you may look at the game, is changed by the user in the Deck-o-Tron menu; tell them so.",
    "inputSchema": {"type": "object", "additionalProperties": False, "minProperties": 1, "properties": {
        SAID.get(name, name): {"type": "string", "enum": [*OPTIONS[name], *(("louder", "quieter") if name == "volume" else ())]} for name in BY_VOICE}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "storage_report",
    "description": "What takes up space: free space per drive, the biggest games, and games not played for a year with their size; "
                   "'unknown' means that Steam has no date, not that it was never played: say so. Only reads. You cannot delete or move anything: the user "
                   "does that on Steam's storage page, which show_place opens with the topic storage_and_moving_games.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}, {
    "name": "game_trouble",
    "description": "Why an installed game may not start, hangs, shows only black, crashes or runs badly: for a game that runs now, whether it still does anything (watched for some seconds); what Steam's log said when it ended, a cause if one was found "
                   "there, its launch options, what was updated since it last ran, the state of its files, its last starts, the Proton version, "
                   "what players report on ProtonDB and what Valve's Deck test says, and what to try first. Leave the name out for the game "
                   "that was started last. A start that ended within a minute may be a crash, or the user closed it. Only reads; it asks ProtonDB and Valve with the number of the game, so use it only for questions "
                   "about trouble with a game or how well it runs.",
    "inputSchema": {"type": "object", "additionalProperties": False, "properties": {"name": {"type": "string"}}},
    "annotations": {"readOnlyHint": True, "openWorldHint": True},
}, {
    "name": "launch_options",
    "description": "For a game that does not start and has launch options, which mostly start an add-on such as frame generation. 'try_without' "
                   "starts it once without them, watches for up to a minute whether it runs, and sets them again as before: the quickest proof. "
                   "'remove' takes them away for good; 'put_back' sets removed ones again, also days later. The user confirms with a button, so do not ask yourself.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["name", "action"], "properties": {
        "name": {"type": "string"}, "action": {"type": "string", "enum": ["try_without", "remove", "put_back"]},
        "remedy": {"type": "string", "enum": ["disable_vkbasalt"], "description": "only if try_next of game_trouble names it; the same for try_without and remove"}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "look_at_screen",
    "description": "Take one picture of the running game and see it. Only when the user wants help with what is on the screen: they are "
                   "stuck, ask what something is, or want text read or translated. They are asked on screen first, so do not ask yourself. "
                   "Once per question.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}, {
    "name": "start_tour",
    "description": "Start the guided tour through Deck-o-Tron itself: how to talk to it and what it can do. For when somebody wants a tour, "
                   "an introduction or to be shown everything, or is new here and asks how this works.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
}, {
    "name": "remember",
    "description": "Write a short note that is kept for later talks. Only when the user asks for it, such as 'remember that …' or 'note the code'. "
                   "about 'game' for something in the running game, such as a code, a hint or where they are; 'user' for what they like or how "
                   "they play. If it corrects a note, give the number of the old one in instead_of. The bubble shows it, with a button to take it back.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["text", "about"], "properties": {
        "text": {"type": "string", "maxLength": 160, "description": "the fact in the user's language, short, with every digit and name exactly as said"},
        "about": {"type": "string", "enum": ["game", "user"]}, "instead_of": {"type": "array", "items": {"type": "integer"}}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "forget",
    "description": "Remove notes by their numbers, only when the user asks for it. The bubble shows it, with a button to take it back.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["ids"], "properties": {
        "ids": {"type": "array", "items": {"type": "integer"}, "minItems": 1}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}, {
    "name": "undo_last_change",
    "description": "Take back the last change: frame rate, power limit or removed launch options. The user confirms it with a button.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
}]


def deck_status(source: str = "auto") -> dict:
    if source == "deck" or (source == "auto" and status.is_deck()):
        return status.status()
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def game_trouble(name: str = "", home: Path | None = None, ask=lookup.ask) -> dict:
    home = home or Path.home()
    games = status.library(home)
    try:
        appid, title = find_game(name, games) if name else (last := trouble.last_started(home), games.get(last))
    except Refused as no:
        return {"done": False, "reason": str(no)}
    if not title:
        return {"done": False, "reason": "it is not known which game was started last; ask for the title"}
    known = trouble.facts(home, appid)
    others = ask(appid) if known["steam_game"] else {}
    return {"game": title, **known, **others, "try_next": trouble.next_steps(known, others)}


def call(name: str, arguments: dict) -> dict:
    if name == "change_performance":
        return ask_hub({"do": "change_performance", **arguments})
    if name == "start_game":
        return ask_hub({"do": "start_game", "name": arguments.get("name", "")})
    if name == "stop_game":
        return ask_hub({"do": "stop_game"}, timeout=100)          # there may be a second question
    if name == "show_place":
        return ask_hub({"do": "show_place", "topic": arguments.get("topic", ""), "game": arguments.get("game")})
    if name == "decky_plugin":
        return ask_hub({"do": "decky_plugin", "name": arguments.get("name"), "remedy": arguments.get("remedy")})
    if name == "change_yourself":
        return ask_hub({"do": "adjust", **{MEANT.get(key, key): value for key, value in arguments.items() if MEANT.get(key, key) in BY_VOICE}})
    if name == "storage_report":
        return status.storage() if status.is_deck() else json.loads(FIXTURE.with_name("storage_fixture.json").read_text(encoding="utf-8"))
    if name == "game_trouble":
        if status.is_deck():
            return game_trouble(str(arguments.get("name") or ""))
        return json.loads(FIXTURE.with_name("trouble_fixture.json").read_text(encoding="utf-8"))
    if name == "launch_options":
        return ask_hub({"do": "launch_options", "name": arguments.get("name", ""), "action": arguments.get("action", ""), "remedy": arguments.get("remedy")}, timeout=100)
    if name == "look_at_screen":
        return ask_hub({"do": "look"})
    if name == "start_tour":
        return ask_hub({"do": "start_tour"})
    if name == "remember":
        return ask_hub({"do": "remember", "text": str(arguments.get("text") or ""), "about": arguments.get("about", "user"), "instead_of": arguments.get("instead_of") or []})
    if name == "forget":
        return ask_hub({"do": "forget", "ids": arguments.get("ids") or []})
    if name == "undo_last_change":
        return ask_hub({"do": "undo"})
    performance = ask_hub({"do": "performance"}, timeout=5)
    return deck_status() | ({"performance": performance} if "frame_rate" in performance else {})


def answer(request: dict) -> dict | None:
    """One JSON-RPC request in, one response out; notifications get none."""
    if "id" not in request:
        return None
    params = request.get("params") or {}
    match request.get("method"):
        case "initialize":
            wanted = params.get("protocolVersion")
            result = {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0],
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "deck", "version": "0.1.0"}}
        case "ping":
            result = {}
        case "tools/list":
            result = {"tools": TOOLS}
        case "tools/call" if params.get("name") in {tool["name"] for tool in TOOLS}:
            told = call(params["name"], params.get("arguments") or {})
            picture = {"type": "image", "data": told.pop("image"), "mimeType": told.pop("type")} if "image" in told else None
            result = {"content": [*([picture] if picture else []), {"type": "text", "text": json.dumps(told, ensure_ascii=False)}]}
        case "tools/call":
            return _error(request, -32602, f"unknown tool: {params.get('name')}")
        case method:
            return _error(request, -32601, f"unknown method: {method}")
    return {"jsonrpc": "2.0", "id": request["id"], "result": result}


def _error(request: dict, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": code, "message": message}}


def main() -> int:
    if "--self-test" in sys.argv:
        source = sys.argv[sys.argv.index("--source") + 1] if "--source" in sys.argv else "auto"
        print(json.dumps(deck_status(source), ensure_ascii=False, indent=2))
        return 0
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            response = answer(json.loads(line))
        except (ValueError, AttributeError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if response:
            print(json.dumps(response, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
