"""Another brain than Claude Code: any address that speaks the OpenAI protocol, such as a model at home. Same interface as ClaudeSession.

A small loop of our own instead of a framework: the model may use our tools and nothing else, a few rounds per question. What it says is checked from outside:
a value of the Deck that no tool has reported in this answer is a guess. Then the answer is thrown away and the model is sent to look.
Side effects: sends persona, questions, notes, answers of our tools and pictures the user has allowed to that address, and to no other: redirects are refused.
"""
import asyncio
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, suppress
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from . import trace
from .answer import MOODS
from .claude_session import BrainError, Done, ModelGone, Text, ToolUse
from .deck_tools import TOOLS
from .small import tuned

log = logging.getLogger(__name__)

ROUNDS = 5              # of the model for one question, tools included
KEPT = 8                # questions with their answers that stay in the conversation; what tools said is only kept for the current one
TURN_TIMEOUT_S = 150
LIMIT = 16000           # tokens of one answer: only against running away, thinking counts as well
# Thinking costs seconds here and brings nothing that can be measured. There is no common word for "do not": an address that refuses one gets the next.
# The last of the first line is for servers at home (llama.cpp, vLLM, omlx).
LESS_THINKING = ({"thinking": {"type": "disabled"}, "reasoning_effort": "low", "chat_template_kwargs": {"enable_thinking": False}}, {"reasoning_effort": "low"}, {})
LOOK = "(That was a guess: no tool has reported this value. Call the fitting tool first, then answer again in the same form.)"

# The second try goes without the persona: its examples are all words, and a small model copies them instead of calling anything.
CHOOSE = ("You operate a Steam Deck and its voice companion Deck-o-Tron, whose own looks, volume and notes you can change as well. The user speaks German or English through speech "
          "recognition, so words may be garbled. Call the one tool that does what they want or that knows the answer. Only call a tool, write nothing.")
TALK = {"type": "function", "function": {"name": "just_talk", "description": "Nothing to do and nothing to look up: chat, a joke, thanks, feelings, a question about you or about the notes that stand above. "
        "Also when no other tool fits.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}


def _numbers(field: dict) -> list[str]:
    """The numbers that may stand here beside a word, as text."""
    return [str(n) for one in field.get("anyOf", []) if one.get("type") == "integer" for n in range(one["minimum"], one["maximum"] + 1)]


def numbers_as_text(schema: dict) -> dict:
    """The arguments, where a number beside a word may come in quotation marks too. Otherwise a small model that opens them out of habit can only go on with the word:
    Gemma 4 E2B made "unlimited" of a frame rate of forty, 5 of 5 times (fine-tuning session, 2027-01-01)."""
    return schema | {"properties": {name: field | {"anyOf": [*field["anyOf"], {"enum": numbers}]} if (numbers := _numbers(field)) else field for name, field in schema.get("properties", {}).items()}}


def text_as_numbers(arguments: dict, schema: dict) -> dict:
    """And back, for the tool."""
    fields = schema.get("properties", {})
    return {name: int(value) if isinstance(value, str) and value in _numbers(fields.get(name, {})) else value for name, value in arguments.items()}


# The same as a grammar, for servers that know one (llama.cpp, vLLM, omlx): one branch for every tool, with its own arguments.
KNOWN = {**{t["name"]: (t["description"], t["inputSchema"]) for t in TOOLS}, "just_talk": (TALK["function"]["description"], TALK["function"]["parameters"])}
GRAMMAR = {"anyOf": [{"type": "object", "properties": {"tool": {"const": name}, "arguments": numbers_as_text(schema)}, "required": ["tool", "arguments"], "additionalProperties": False}
                     for name, (_, schema) in KNOWN.items()]}
BY_GRAMMAR = ("\nAnswer with one line of JSON, {\"tool\": name, \"arguments\": {…}}, with only those arguments that the user asked for. The tools:\n"
              + "\n".join(f"- {name}: {what} Arguments: {json.dumps(schema.get('properties', {}), ensure_ascii=False)}" for name, (what, schema) in KNOWN.items()))
# And for talking: a small model loses the tags sooner or later, and copies its own mistake from then on (Qwen3.5 4B went over to HTML).
FORM = {"type": "object", "properties": {"say": {"type": "string"}, "show": {"type": "string"}, "mood": {"enum": sorted(MOODS)}}, "required": ["say", "show", "mood"], "additionalProperties": False}
IN_FORM = "\n(Write it as JSON this time, without tags: {\"say\": …, \"show\": …, \"mood\": …})"
IN_TAGS = "\n(Write it in exactly this form, with the tags and nothing outside them: <say>…</say><show>…</show><mood>…</mood>)"       # the short persona names the three parts, not the tags
GOES_ON = re.compile(r'wrong arguments|closest: |"try_next"|call this again|call stop_game|call it again|choose the fitting')         # what a tool says when another step has to follow
MOVE = "(You have not moved: no tool has done it in this answer. If the human wants you elsewhere, call change_yourself now, then answer. Otherwise answer without saying where you are.)"
AGAIN = "(That contained foreign characters. Say it again in the same form, only in the language of the question.)"

AS_TEXT = "(You wrote a tool call as text, so nothing happened. Call the tool properly.)"
_CALL = re.compile(r"</?(invoke|parameter|function|tool_calls?|" + "|".join(t["name"] for t in TOOLS) + r")\b|DSML", re.I)     # DeepSeek-Flash does it now and then
RUNS_ON = 1500          # characters of one answer, or of one call: the longest good ones have a third of that. A small model may go round in circles until the time is up (Qwen3.5 4B did)
STOP = "(That went on without an end. Answer again in the same form, in two short sentences.)"
FIGURE = "(One of the numbers was not reported. Answer again in the same form and copy the numbers from the report, in digits.)"
BACK = 2                # times an answer is sent back

FOREIGN = re.compile(r"[\u0400-\u04ff\u0600-\u06ff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")      # some models slip into another script
_WORDS = "prozent|percent|grad|degrees?|gigabytes?|watt|watts|hertz|stunden?|hours?|minuten?|minutes?|bilder pro sekunde|frames per second"
VALUE = re.compile(rf"\d+(?:[.,:]\d+)?\s*(?:%|°|GB|W\b|Hz|fps|h\b|min\b|{_WORDS})|\b[a-zäöüß-]{{3,}}\s+(?:{_WORDS})\b", re.I)
_NO_NUMBER = re.compile(r"^(ein paar|paar|wie viele?|how many|some|few|many|viele?|noch|die|der|das|den|dem|the|in|pro|per|und|and|eure?|deine?|your|my|meine?|keine?|no|jede|every|alle)\b", re.I)


# Questions about the state of the Deck: we look ourselves before the model is asked. That saves a round, and a model that would rather guess cannot.
STATE = re.compile(
    r"\b(akku\w*|batter\w*|(wie|zu|how|too) (warm|heiß|heiss|hot)|temperatur\w*|temperature|lüfter|(welches|was für ein|what|which) (spiel|game)|(läuft|running) (gerade|right now|now)|"
    r"(wie viel|wieviel|how much) (platz|speicher|space|storage)|wie spät|wie viel uhr|what time)\b", re.I)
# The same for a game that hangs. Not "ich hänge fest", which is about a riddle.
HANGS = re.compile(r"\b(spiel|game|es|it|bildschirm|screen)\b.*\b(hängt|hing|eingefroren|friert|schwarz|frozen|froze|freezes|hangs|hung|black)\b|\b(eingefroren|black screen)\b", re.I)
# Here the model has to choose the tool, but it may not answer without one, whatever it thinks: a guess without a number would not be noticed.
ABOUT_THE_DECK = re.compile(r"\b((wo finde|wo ist|wo stelle|wo kann|where (is|are|do|can)) .*|warum startet|why (won'?t|does)\b.* start\w*)\b", re.I)
# Notes: "noted" and "deleted" may only be said when the tool has done it in this answer. Seen with DeepSeek-Flash on 2026-12-30: it said both and did neither.
ABOUT_NOTES = re.compile(r"\b(merk|notier|notiz|zettel|vergiss|vergess|lösch|streich|speicher|schreib|remember|note|forget|delete|remove|erase|save|write)\w*", re.I)
_WAS_IT = re.compile(r"\b(gemerkt|notiert|gelöscht|vergessen|gespeichert|aufgeschrieben|noted|remembered|forgotten|deleted|removed|erased|saved|written)\b", re.I)
CLAIMS = {"remember": re.compile(r"\b(notiert|gemerkt|gespeichert|aufgeschrieben|noted|saved|remembered|written down)\b|\b(merke ich mir|ich merke mir(?! nur)|steht (jetzt|nun|ab jetzt)\b.*\bauf|i('ll| will) remember)\b", re.I),
          "forget": re.compile(r"\b(gelöscht|vergessen|gestrichen|entfernt|weg|deleted|forgotten|erased|removed|gone)\b", re.I)}
# In any other talk, only what can mean nothing else: "removed" may be about launch options, and an English "Noted." is a joke.
NOTED = re.compile(r"\b(notiert|gemerkt)\b|\bich merke mir(?! nur)\b|\b(notiz\w*|zettel) (ist |sind )?(gespeichert|gelöscht)\b|\bnotes? (is |are )?(saved|deleted)\b", re.I)
_NOT = re.compile(r"\b(nicht|nichts|nie|noch nie|kein\w*|not|nothing|never|no|\w+n't)\b", re.I)
CLAIMED = ("(You said that something was noted or deleted, but in this answer no tool has done it. If the human asks for it, call remember or forget now. "
           "Otherwise answer again in the same form without claiming it; what already stands in the notes, say that it stands there.)")
_MISHEARD = re.compile(r"\b(merk|notier)t ihr\b", re.I)       # what recognition makes of "Merk dir"; nobody talks to one companion in the plural
# Wishes about its own looks and voice: here, too, a word without the deed is worth nothing.
ABOUT_ITSELF = re.compile(
    r"\b(stell|stelle|mach|mache|änder\w*|wechs\w*|geh|sprich|red|rede|kannst du|set|make|change|turn|move|speak|talk|can you)\b.*"
    r"\b(augen\w*|eyes?|eye colou?r|deine \w*\s?farbe|your colou?r|lauter|leiser|louder|quieter)\b", re.I)
_WHERE = r"(oben|unten|links|rechts|mitte|ecke|top|bottom|left|right|cent(er|re)|corner)\b"
_PLACE = re.compile(r"^(\W*\w+,? ){0,3}(geh|rück\w*|rutsch\w*|spring|hüpf|wander\w*|setz dich|move|go|sit|jump)\b.*\b" + _WHERE
                    + r"|\b((ver)?schieb\w*|beweg\w*|setz\w*|stell\w*|zieh\w*|platzier\w*|mach\w*|kannst du|könntest du|geh\w*|move|put|place|shift)\b.*\b(dich|yourself|deine augen|your eyes|you)\b.*\b"
                    + _WHERE, re.I)
_CORNER = re.compile(r"\b" + _WHERE, re.I)
# And whatever way the wish was put: it may not say that it sits somewhere now, or has moved, unless it has done that in this answer.
_ME = r"((ich|^\W*|>\W*)(\s*)(bin|sitze|stehe|hocke|throne\w*|residiere|wohne)|(bin|sitze|stehe|hocke|throne) (ich|jetzt|nun|schon|bereits|da)|(meine )?augen (sitzen|sind|stehen)|i'?m|i am|i sit|i have moved|i'?ve moved|(my )?eyes (are|sit))\b"
MOVED = re.compile(r"\b" + _ME + r".*\b" + _WHERE + r"|\b" + _WHERE + r".*\b" + _ME, re.I)
ENOUGH = re.compile(r"[.!?](?=[\s<])|</\w+>")


def guessed(text: str, known: str) -> str:
    """The first value with a unit in ``text`` that is not in ``known``, or nothing. Figures and words: "58 %", "vierzig Minuten"."""
    known = " ".join(known.casefold().split())
    for found in VALUE.finditer(text):
        value = " ".join(found[0].casefold().split())
        if not _NO_NUMBER.match(value) and value not in known and not (value[0].isdigit() and re.match(r"[\d.,:]+", value)[0] in known):
            return found[0]
    return ""


_FIGURE = re.compile(r"\d+(?:[.,]\d+)?")


def misread(text: str, known: str) -> bool:
    """Whether ``text`` has a number, in digits, that is not in ``known``. Rounded ones are fine, and so are small ones: two games, step 3."""
    numbers = [float(n.replace(",", ".")) for n in _FIGURE.findall(known)]
    return any(n > 12 and not any(n == k or k % 1 and n % 1 == 0 and abs(n - k) < 1 for k in numbers) for n in (float(n.replace(",", ".")) for n in _FIGURE.findall(text)))


def claimed(text: str, done: set[str]) -> bool:
    """Whether a sentence in ``text`` says that a note was made or deleted, although that tool is not in ``done``."""
    sentences = [s for s in re.split(r"[.!?\n]|</?\w+>", text) if not _NOT.search(s)]
    return any(claim.search(s) for tool, claim in CLAIMS.items() if tool not in done for s in sentences)


def understood(text: str) -> str:
    """``text`` with "Merkt ihr ...?" turned back into the "Merk dir ..." that was said."""
    put_right = _MISHEARD.sub(lambda m: f"{m[1]} dir", text)
    return text if put_right == text else re.sub(r"\?\s*$", ".", put_right)


def as_tags(raw: str) -> str:
    """As much of {"say": …, "show": …, "mood": …} as is there, in the tags that everybody else writes. It only ever grows with ``raw``."""
    out = ""
    for key in ("say", "show", "mood"):
        if not (found := re.search(rf'"{key}"\s*:\s*"((?:\\u[0-9a-fA-F]{{4}}|\\[^u]|[^"\\])*)("?)', raw)):
            break
        out += f"<{key}>" + json.loads(f'"{found[1]}"', strict=False).replace("<", "‹") + (f"</{key}>" if found[2] else "")
        if not found[2]:
            break
    return out


def with_titles(grammar: dict, games) -> dict:
    """The grammar with the installed titles in place of free text, wherever a game is meant."""
    if not games:
        return grammar
    branches = json.loads(json.dumps(grammar))
    for branch in branches["anyOf"]:
        arguments, tool = branch["properties"]["arguments"].get("properties", {}), branch["properties"]["tool"]["const"]
        for name in ("name", "game"):
            if name in arguments and tool != "decky_plugin":
                arguments[name] = {"type": "string", "enum": sorted(set(games))}
    return branches


def allowed(address: str) -> bool:
    """Encrypted, or within the house: the key and everything that is said must not cross the internet in the open."""
    parts = urlsplit(address)
    if parts.scheme == "https" and parts.hostname:
        return True
    if parts.scheme != "http" or not parts.hostname:
        return False
    with suppress(ValueError):
        ip = ip_address(parts.hostname)
        return ip.is_private or ip.is_loopback or ip in _SHARED
    return parts.hostname == "localhost" or parts.hostname.endswith((".local", ".lan", ".home.arpa"))


class _Shared:
    """100.64.0.0/10, where NetBird and Tailscale put their machines; Python does not call it private."""

    def __contains__(self, ip) -> bool:
        return ip.version == 4 and int(ip) >> 22 == int(ip_address("100.64.0.0")) >> 22


_SHARED = _Shared()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


class _Refused(Exception):
    """400: something in the request is not to its liking."""

    def __init__(self, model: bool, body: bytes = b"") -> None:
        self.model, self.body = model, body


class Unreached(BrainError):
    """Nobody answers at the address: a server at home that is off, or no network."""
    hint = "unreached"


class KeyRefused(BrainError):
    hint = "key"


class NoCredit(BrainError):
    """The account behind the key has to be topped up."""
    hint = "credit"


class Busy(BrainError):
    """Too many questions at once, a limit for the month, or the service has too much to do."""
    hint = "busy"


def failure(code: int, body: bytes) -> Exception:
    """What an error of the address means."""
    about_model = b"model" in body.lower()
    if code == 402 or any(sign in body.lower() for sign in (b"insufficient_quota", b"credit balance", b"billing_error")):
        kind = NoCredit
    elif code == 401 or code == 403 and not about_model:
        kind = KeyRefused
    elif code in (429, 503, 529):
        kind = Busy
    else:
        kind = ModelGone if code in (403, 404) else BrainError
    return _Refused(about_model, body) if code == 400 and kind is not NoCredit else kind(f"the address answers {code}")


SHORT = 160             # characters of what a tool said that stay in the talk: enough to see that it was done


def _deeds(messages: list[dict], number: int = 0) -> list[dict]:
    """Calls and their results of one answer, shortened; everything else that was said back and forth is left out. The calls get names of their own: some addresses refuse a
    name that comes twice, and Anthropic's thoughts may only come back in the answer they were thought for."""
    out, name = [], lambda old: f"past{number}_{old}"[:60]
    for message in messages:
        if message.get("tool_calls"):
            out.append({"role": "assistant", "content": None, "tool_calls": [call | {"id": name(call["id"])} for call in message["tool_calls"]]})
        elif message["role"] == "tool":
            out.append(message | {"tool_call_id": name(message["tool_call_id"]), "content": message["content"][:SHORT]})
    return out


def told_how(messages: list[dict], form: str) -> list[dict]:
    """The talk with a line at its end about the form of the answer."""
    *before, last = messages
    return [*before, last | {"content": last["content"] + form}] if last["role"] == "user" and isinstance(last["content"], str) else [*messages, {"role": "user", "content": form.strip()}]


class HarnessSession:
    """``key_file`` holds the key, if there is one; ``header`` is where the address wants it. ``unknown`` is shown if the model will not look things up,
    ``unchanged`` if it keeps saying that it has noted or deleted something and has not.
        ``settings``: sent along with every request, see ``small.py``; an address that refuses them does not get them again.
        ``decide_first``: for small models. The tool is chosen with a short instruction, without the persona; then it talks, without the tools.
        ``games``: installed titles; then it cannot choose one that is not there."""

    PATH, LESS, MOST = "/chat/completions", LESS_THINKING, LIMIT

    def __init__(self, persona: str, *, address: str, model: str, key_file: Path | None = None, header: str = "Authorization", earlier: str = "",
                 reminder: str = "", hub: str = "", notes: Callable[[], str] | None = None, unknown: str = "?",
                 unchanged: str = "?", decide_first: bool = False, games: list[str] | tuple = (), settings: dict | None = None) -> None:
        if not allowed(address):
            raise BrainError("the address has to begin with https, or be in the home network")
        self._url, self._model, self._key_file, self._header = address.rstrip("/") + self.PATH, model, key_file, header
        self._unknown, self._unchanged, self._must_look, self._less, self._can_force, self._can_schema, self._in_form = unknown, unchanged, False, 0, True, True, decide_first
        self._decide_first, self._settings, self._settings_proved = decide_first, settings or {}, False
        self._grammar, self._choose_from = with_titles(GRAMMAR, games), CHOOSE + (f"\nInstalled games: {', '.join(games)}." if games else "")
        self._system, self._reminder, self._hub, self._notes = persona, reminder, hub, notes
        self._games, self._told, self._saw = " ".join(games), "", False         # what the tools said in this answer, and whether a picture was among it
        self._talk: list[dict] = []             # questions and answers so far, without tools
        self._deeds: dict[int, list[dict]] = {}         # for each of these answers: which tools were called for it, and in short what they said
        self._shows_deeds, self._answered = not decide_first, 0         # a small model is asked in two steps and was tuned without
        self._offered = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["inputSchema"]}} for t in TOOLS]
        self._tools: asyncio.subprocess.Process | None = None

    async def warm(self, question: str) -> None:
        """Have the model loaded before the first real question: that can take half a minute. A server that is off now may be there later."""
        try:
            async for _ in self.ask(question):
                pass
        except (BrainError, TimeoutError) as exc:
            log.warning("the brain does not answer yet: %s", exc)
        self._talk.clear()

    async def ask(self, text: str) -> AsyncIterator[Text | ToolUse | Done]:
        text = understood(text)
        notes = await asyncio.to_thread(self._notes) if self._notes else ""
        # "The other two as well" belongs to the question before it. Whoever asks what was noted may be told "noted".
        on_notes = bool(ABOUT_NOTES.search(" ".join([text, *(m["content"] for m in self._talk[-2:-1])]))) and not _WAS_IT.search(text)
        done: set[str] = set()
        self._told, self._saw = "", False
        question = {"role": "user", "content": (f"{notes}\n\n" if notes else "") + text + self._reminder}
        messages = [{"role": "system", "content": self._system}, *(self._with_deeds() if self._shows_deeds else self._talk), question]
        start = len(messages)
        answer, spent, looked, sent_back, force, fault, late = "", Counter(), False, 0, False, "", False
        self._must_look = bool(ABOUT_THE_DECK.search(text) or ABOUT_ITSELF.search(text) or _PLACE.search(text))
        if first := "game_trouble" if HANGS.search(text) else "deck_status" if STATE.search(text) else "":
            yield ToolUse(f"mcp__deck__{first}")
            told, _ = await self._use(first, "{}")
            with suppress(ValueError, AttributeError):          # the games stand in the persona already; a long list would be read anew every time
                told = json.dumps({name: value for name, value in json.loads(told).items() if name != "installed_games"}, ensure_ascii=False)
            messages += [{"role": "assistant", "content": None, "tool_calls": [{"id": "look", "type": "function", "function": {"name": first, "arguments": "{}"}}]},
                         {"role": "tool", "tool_call_id": "look", "content": told}]
            looked = True
        if self._decide_first and not (looked and first == "deck_status"):          # decide first, without the persona; then talk, without the tools
            choosing = [*self._talk[-2:], {"role": "user", "content": (f"{notes}\n\nThat was the background. " if notes else "") + f'The user says now: "{text}"'}, *messages[start:]]         # else Gemma E2B noted our own line about the running game
            async with asyncio.timeout(TURN_TIMEOUT_S):
                for step in range(4):
                    name, arguments = await self._choose(choosing)          # one step at a time
                    if name in ("", TALK["function"]["name"]):
                        break
                    yield ToolUse(f"mcp__deck__{name}")
                    told, picture = await self._use(name, arguments)
                    with suppress(ValueError, AttributeError):
                        done |= {name} if json.loads(told).get("done") is True else set()
                    news = [{"role": "assistant", "content": None, "tool_calls": [{"id": f"step{step}", "type": "function", "function": {"name": name, "arguments": arguments}}]},
                            {"role": "tool", "tool_call_id": f"step{step}", "content": told}]
                    if picture:
                        news.append({"role": "user", "content": [{"type": "image_url", "image_url": {"url": picture}}]})
                    messages, choosing, looked = messages + news, choosing + news, True
                    if not GOES_ON.search(told) and not picture:
                        break
            self._must_look = False
        async with asyncio.timeout(TURN_TIMEOUT_S):
            for turn in range(ROUNDS):
                said, held, calls, wrong, raw, shown, usage, bad = "", "", {}, "", "", "", {}, ""
                in_form = self._decide_first and self._can_schema and self._in_form
                choosing = [{"role": "system", "content": CHOOSE}, *self._talk[-2:], {"role": "user", "content": (f"{notes}\n\n" if notes else "") + text}]
                talk = messages if in_form or not self._decide_first else told_how(messages, IN_TAGS)
                async with aclosing(self._stream(choosing if force and not self._decide_first else talk, last=self._decide_first or turn == ROUNDS - 1,
                                                 force=force and not self._decide_first, more=(TALK,) if force else (), schema=FORM if in_form else None)) as stream:
                    async for delta in stream:
                        usage = delta.get("usage") or usage
                        for call in delta.get("tool_calls") or []:
                            kept, what = calls.setdefault(call.get("index", 0), {"id": "", "name": "", "arguments": ""}), call.get("function") or {}
                            kept["id"], kept["name"] = call.get("id") or kept["id"], kept["name"] + (what.get("name") or "")
                            kept["arguments"] += what.get("arguments") or ""
                        if in_form:
                            raw += delta.get("content") or ""
                            if raw.strip() and not raw.lstrip().startswith("{"):          # this address does not hold to it
                                in_form = self._in_form = False
                                held = raw
                            else:
                                held, shown = held + as_tags(raw)[len(shown):], as_tags(raw)
                        else:
                            held += delta.get("content") or ""
                        cut = max((m.end() for m in ENOUGH.finditer(held)), default=0)      # a value is judged with its unit, so whole sentences only
                        if cut and not wrong and not on_notes:      # there the whole answer is judged before a word is said
                            piece, held = held[:cut], held[cut:]
                            wrong = self._fault(piece, notes + text, looked, done)
                            bad = piece if wrong else ""
                            if not wrong:
                                said += piece
                                if not late:
                                    yield Text(piece)
                        if len(said) + len(held) > RUNS_ON or any(len(call["arguments"]) > RUNS_ON for call in calls.values()):
                            wrong, held, calls = STOP, "", {}
                            break
                trace.note("model", round=turn, text=raw or said + held, calls=list(calls.values()), usage=usage, fault=wrong, held_back=bad)
                spent.update({name: count for name, count in usage.items() if isinstance(count, int)})
                if not wrong and held and not calls:
                    wrong = CLAIMED if on_notes and claimed(held, done) else self._fault(held, notes + text, looked, done)
                    if not wrong and not late:
                        said += held
                        yield Text(held)
                answer += "" if late else said
                if force and calls and all(call["name"] == TALK["function"]["name"] for call in calls.values()):         # nothing to do after all: then it hears what was wrong
                    if late:
                        break
                    messages.append({"role": "user", "content": fault})
                    force = False
                    continue
                if calls:
                    messages.append({"role": "assistant", "content": said or None, "tool_calls": [
                        {"id": c["id"] or f"call{turn}{i}", "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}} for i, c in calls.items()]})
                    for i, call in calls.items():
                        yield ToolUse(f"mcp__deck__{call['name']}")
                        told, picture = await self._use(call["name"], call["arguments"])
                        with suppress(ValueError, AttributeError):
                            done |= {call["name"]} if json.loads(told).get("done") is True else set()
                        messages.append({"role": "tool", "tool_call_id": call["id"] or f"call{turn}{i}", "content": told})
                        if picture:
                            messages.append({"role": "user", "content": [{"type": "image_url", "image_url": {"url": picture}}]})
                    looked, force = True, False
                    if late:            # what it says about it has been heard already
                        if '"done": false' in self._told:
                            yield Text(f"<show>{self._unknown}</show><mood>doubtful</mood>")
                        break
                    continue
                if late:
                    break
                if wrong == AS_TEXT and said and not calls and not looked and turn < ROUNDS - 1:         # it said that it is done and wrote the call as text: then the deed has to follow
                    messages += [{"role": "assistant", "content": said}, {"role": "user", "content": wrong}]
                    fault, force, late = wrong, True, True
                    continue
                if wrong and not said and sent_back < BACK:
                    trace.note("held_back", text=held or raw, why=wrong)
                    log.warning("held back: %s", {LOOK: "a guessed value", MOVE: "a move that was not made", CLAIMED: "a deed that was not done", AS_TEXT: "a tool call written as text", STOP: "an answer without an end", FIGURE: "a figure that no tool has reported"}.get(wrong, "foreign characters"))       # not the words: that would log what is said
                    sent_back, fault = sent_back + 1, wrong
                    force = wrong in (LOOK, MOVE, CLAIMED, AS_TEXT)          # told in words, a small model goes on talking: it copies the examples of the persona, which are all words
                    messages.append({"role": "user", "content": wrong})
                    continue
                if wrong == CLAIMED and said:           # the claim is left out, and the bubble says how it is
                    rest = ("" if "</say>" in said else "</say>") + ("" if "<show>" in said or not on_notes else f"<show>{self._unchanged}</show><mood>neutral</mood>")          # nobody asked about notes: then the bubble repeats what was said
                    answer += rest
                    yield Text(rest)
                if wrong and not said:
                    answer = f"<say></say><show>{self._unchanged if on_notes and wrong in (CLAIMED, AS_TEXT) and not done else self._unknown}</show><mood>doubtful</mood>"
                    yield Text(answer)
                break
        self._talk = [*self._talk, {"role": "user", "content": text}, {"role": "assistant", "content": answer}][-2 * KEPT:]
        self._answered += 1
        self._deeds[id(self._talk[-1])] = _deeds(messages[start:], self._answered)
        self._deeds = {id(m): self._deeds[id(m)] for m in self._talk if id(m) in self._deeds}
        yield Done(dict(spent) | {"input_tokens": spent["prompt_tokens"], "output_tokens": spent["completion_tokens"]})

    def _with_deeds(self) -> list[dict]:
        """The talk with the tools that were used for every answer. Without them a model sees nothing but answers that say "done", and learns that saying so is enough (DeepSeek-Flash did)."""
        out = []
        for message in self._talk:
            out += [*self._deeds.get(id(message), ()), message]
        return out

    def interrupted(self, text: str, shown: str) -> None:
        """The user talked over the answer. What stood there belongs to the talk all the same, or "no, don't" means nothing the next time."""
        self._talk = [*self._talk, {"role": "user", "content": text}, {"role": "assistant", "content": f"<say></say><show>{shown or '…'}</show><mood>neutral</mood>"}][-2 * KEPT:]

    async def close(self) -> None:
        tools, self._tools = self._tools, None
        if tools and tools.returncode is None:
            with suppress(ProcessLookupError):
                tools.terminate()
            await tools.wait()

    # -- internals --------------------------------------------------------
    async def _choose(self, talk: list[dict]) -> tuple[str, str]:
        """The name of a tool and its arguments as JSON, or nothing. By a grammar if the address knows one: then the model cannot do anything but choose."""
        if self._can_schema:
            plain = [m if "tool_calls" not in m and m["role"] != "tool" else {"role": "user", "content": f"(The tool says: {m['content']})"} if m["role"] == "tool" else
                     {"role": "assistant", "content": json.dumps({"tool": (f := m["tool_calls"][0]["function"])["name"], "arguments": json.loads(f["arguments"] or "{}")}, ensure_ascii=False)}
                     for m in talk]
            text = ""
            try:
                async with aclosing(self._stream([{"role": "system", "content": self._choose_from + BY_GRAMMAR}, *plain], last=True, schema=self._grammar)) as stream:
                    async for delta in stream:
                        text += delta.get("content") or ""
                        if len(text) > RUNS_ON:
                            break
                chosen = json.loads(text)
                if chosen["tool"] in KNOWN:
                    return chosen["tool"], json.dumps(text_as_numbers(chosen.get("arguments") or {}, KNOWN[chosen["tool"]][1]), ensure_ascii=False)
            except (ValueError, KeyError, TypeError):
                if text.lstrip().startswith("{"):         # it does know the grammar and was cut off: this once in the usual way
                    return await self._choose_by_call(talk)
            except BrainError as exc:
                if isinstance(exc, (Unreached, ModelGone)):
                    raise
            log.warning("the address knows no grammar, so the tool is asked for in the usual way")
            self._can_schema = False
        return await self._choose_by_call(talk)

    async def _choose_by_call(self, talk: list[dict]) -> tuple[str, str]:
        calls: dict = {}
        async with aclosing(self._stream([{"role": "system", "content": CHOOSE}, *talk], last=False, force=True, more=(TALK,))) as stream:
            async for delta in stream:
                for call in delta.get("tool_calls") or []:
                    kept, what = calls.setdefault(call.get("index", 0), {"name": "", "arguments": ""}), call.get("function") or {}
                    kept["name"], kept["arguments"] = kept["name"] + (what.get("name") or ""), kept["arguments"] + (what.get("arguments") or "")
                if any(len(call["arguments"]) > RUNS_ON for call in calls.values()):
                    return "", ""
        chosen = next(iter(calls.values()), {"name": "", "arguments": ""})
        return chosen["name"], chosen["arguments"] or "{}"

    def _fault(self, piece: str, known: str, looked: bool, done: set[str]) -> str:
        """What the model has to hear about this piece of its answer, or nothing if it may be said."""
        if _CALL.search(piece):
            return AS_TEXT
        if FOREIGN.search(piece) and not FOREIGN.search(known):
            return AGAIN
        if not done and not _WAS_IT.search(known) and any(NOTED.search(s) and not _NOT.search(s) for s in re.split(r"[.!?\n]|</?\w+>", piece)):
            return CLAIMED
        if self._decide_first and self._told and not self._saw and misread(piece, " ".join([known, self._told, self._games, *(m["content"] for m in self._talk)])):
            return FIGURE           # a large model writes them in words, as it is asked to, and gets them right
        if "change_yourself" not in done and _CORNER.search(known) and MOVED.search(piece) and not _NOT.search(piece):
            return MOVE
        return LOOK if not looked and (self._must_look or guessed(piece, known)) else ""

    async def _stream(self, messages: list[dict], last: bool, force: bool = False, more: tuple = (), schema: dict | None = None) -> AsyncIterator[dict]:
        """What the model sends, piece by piece. Leaving early closes the connection, which stops it."""
        body = {"model": self._model, "messages": messages, "stream": True, "max_completion_tokens" if "//api.openai.com/" in self._url else "max_tokens": self.MOST}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "call", "strict": True, "schema": schema}}
            if schema is FORM:
                body["messages"] = told_how(messages, IN_FORM)
        if not last:                # in the last round it has to answer
            body["tools"] = [*self._offered, *more]
            if force and self._can_force:
                body["tool_choice"] = "required"
        settings, without, before = self._settings, False, self._less
        while True:
            try:
                async for delta in self._send(tuned(body | self.LESS[self._less], settings)):
                    if not self._settings_proved:
                        self._settings, self._settings_proved = settings, True
                    yield delta
                return
            except _Refused as no:              # said at once, before a word of the answer
                if settings and not self._settings_proved and not without:          # not every address knows top_k and the like
                    settings, without = {}, True
                    continue
                if without and not settings:            # it was not them
                    settings = self._settings
                if schema is FORM and "response_format" in body:          # then in tags, like everybody else
                    del body["response_format"]
                    body["messages"], self._in_form = told_how(messages, IN_TAGS), False
                    continue
                if schema and schema is not FORM:
                    raise BrainError("the address knows no grammar") from None
                if body.pop("tool_choice", None):
                    self._can_force = False
                    continue
                if self._less == len(self.LESS) - 1 or not self._about_thinking(no.body):
                    self._less = before             # it was something else, so the next question is asked as before
                    raise (ModelGone if no.model else BrainError)("the address answers 400") from None
                self._less += 1

    def _about_thinking(self, said: bytes) -> bool:
        """Whether a refusal may be about our words for thinking less. Addresses in general do not say, so all of them are tried."""
        return True

    def _request(self, body: dict) -> urllib.request.Request:
        headers = {"Content-Type": "application/json", "x-bf-passthrough-extra-params": "true"}     # Bifrost drops "thinking" without it; others ignore it
        if self._key_file:
            key = self._key_file.read_text().strip()
            headers[self._header] = f"Bearer {key}" if self._header == "Authorization" else key
        return urllib.request.Request(self._url, json.dumps(body).encode(), headers)

    def _delta(self, piece: dict) -> dict:
        return dict(((piece.get("choices") or [{}])[0]).get("delta") or {}) | {"usage": piece.get("usage")}

    async def _send(self, body: dict) -> AsyncIterator[dict]:
        request, begun = self._request(body), time.perf_counter()
        trace.note("request", to=self._url, model=self._model, talk=body["messages"][1:], persona=body["messages"][0]["content"] == self._system, tools=len(body.get("tools") or ()),
                   settings={name: value for name, value in body.items() if name not in ("messages", "tools", "model", "stream", "response_format")})
        queue, loop, connection = asyncio.Queue(), asyncio.get_running_loop(), []

        def pull() -> None:
            def put(what) -> None:
                with suppress(RuntimeError):
                    loop.call_soon_threadsafe(queue.put_nowait, what)
            def reach():
                for wait in (0.5, None):        # a line that was down for a moment gets a second try
                    try:
                        return urllib.request.build_opener(NoRedirect).open(request, timeout=60)
                    except urllib.error.HTTPError:
                        raise
                    except OSError:
                        if wait is None:
                            raise
                        time.sleep(wait)
            try:
                with reach() as reply:
                    connection.append(reply)
                    for line in reply:
                        if line.startswith(b"data:") and b"[DONE]" not in line:
                            put(json.loads(line[5:]))
                put(None)
            except urllib.error.HTTPError as exc:
                said = exc.read(2000)
                trace.note("refused", code=exc.code, text=said.decode(errors="replace"))
                put(failure(exc.code, said))
            except Exception as exc:
                put(Unreached(f"no answer: {type(exc).__name__}"))
        threading.Thread(target=pull, daemon=True).start()
        thinking = False
        try:
            while (piece := await queue.get()) is not None:
                if isinstance(piece, Exception):
                    raise piece
                delta = self._delta(piece)
                if begun:
                    trace.note("first_piece", ms=round((time.perf_counter() - begun) * 1000))
                    begun = 0
                content = delta.get("content") or ""        # some servers send the thoughts as text
                thinking = (thinking or "<think>" in content) and "</think>" not in content
                delta["content"] = "" if thinking or "<think>" in content else content.rpartition("</think>")[2]
                yield delta
        finally:
            for reply in connection:
                with suppress(OSError):
                    reply.close()

    async def _use(self, name: str, arguments: str) -> tuple[str, str]:
        """One of our tools, through the same program that Claude Code uses: what it says, and a picture as a data address."""
        if name not in {t["name"] for t in TOOLS}:
            return json.dumps({"done": False, "reason": f"there is no tool {name[:40]!r}"}), ""
        try:
            values = json.loads(arguments or "{}")
        except ValueError:
            return json.dumps({"done": False, "reason": "the arguments were not JSON; try again"}), ""
        if not self._tools or self._tools.returncode is not None:
            self._tools = await asyncio.create_subprocess_exec(
                sys.executable, str(Path(__file__).with_name("deck_tools.py")), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env={**os.environ, "DECKOTRON_HUB": self._hub}, limit=2**24)
        begun = time.perf_counter()
        try:
            self._tools.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": values}}).encode() + b"\n")
            reply = json.loads(await self._tools.stdout.readline())
        except (ConnectionError, ValueError):
            await self.close()
            return json.dumps({"done": False, "reason": "the tool did not answer"}), ""
        except asyncio.CancelledError:          # its answer would be taken for that of the next call
            await self.close()
            raise
        content = reply.get("result", {}).get("content", [])
        told = " ".join(c["text"] for c in content if c["type"] == "text") or json.dumps(reply.get("error", {}))
        picture = next((f"data:{c['mimeType']};base64,{c['data']}" for c in content if c["type"] == "image"), "")
        self._told, self._saw = f"{self._told} {arguments} {told}", self._saw or bool(picture)
        trace.note("tool", name=name, arguments=values, result=told, picture_bytes=len(picture) * 3 // 4, ms=round((time.perf_counter() - begun) * 1000))
        return told, picture
