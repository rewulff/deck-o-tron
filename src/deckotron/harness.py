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
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from .claude_session import BrainError, Done, ModelGone, Text, ToolUse
from .deck_tools import TOOLS

log = logging.getLogger(__name__)

ROUNDS = 5              # of the model for one question, tools included
KEPT = 8                # questions with their answers that stay in the conversation; what tools said is only kept for the current one
TURN_TIMEOUT_S = 150
LIMIT = 16000           # tokens of one answer: only against running away, thinking counts as well
# Thinking costs seconds here and brings nothing that can be measured. There is no common word for "do not": an address that refuses one gets the next.
LESS_THINKING = ({"thinking": {"type": "disabled"}, "reasoning_effort": "low"}, {"reasoning_effort": "low"}, {})
LOOK = "(That was a guess: no tool has reported this value. Call the fitting tool first, then answer again in the same form.)"

AGAIN = "(That contained foreign characters. Say it again in the same form, only in the language of the question.)"

AS_TEXT = "(You wrote a tool call as text, so nothing happened. Call the tool properly.)"
_CALL = re.compile(r"</?(invoke|parameter|function|tool_calls?|" + "|".join(t["name"] for t in TOOLS) + r")\b|DSML", re.I)     # DeepSeek-Flash does it now and then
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
_PLACE = re.compile(r"^(\W*\w+,? )?(geh|rück\w*|rutsch\w*|setz dich|beweg dich|move|go|sit)\b.*\b(oben|unten|links|rechts|mitte|ecke|top|bottom|left|right|cent(er|re)|corner)\b", re.I)
ENOUGH = re.compile(r"[.!?](?=[\s<])|</\w+>")


def guessed(text: str, known: str) -> str:
    """The first value with a unit in ``text`` that is not in ``known``, or nothing. Figures and words: "58 %", "vierzig Minuten"."""
    known = " ".join(known.casefold().split())
    for found in VALUE.finditer(text):
        value = " ".join(found[0].casefold().split())
        if not _NO_NUMBER.match(value) and value not in known and not (value[0].isdigit() and re.match(r"[\d.,:]+", value)[0] in known):
            return found[0]
    return ""


def claimed(text: str, done: set[str]) -> bool:
    """Whether a sentence in ``text`` says that a note was made or deleted, although that tool is not in ``done``."""
    sentences = [s for s in re.split(r"[.!?\n]|</?\w+>", text) if not _NOT.search(s)]
    return any(claim.search(s) for tool, claim in CLAIMS.items() if tool not in done for s in sentences)


def understood(text: str) -> str:
    """``text`` with "Merkt ihr ...?" turned back into the "Merk dir ..." that was said."""
    put_right = _MISHEARD.sub(lambda m: f"{m[1]} dir", text)
    return text if put_right == text else re.sub(r"\?\s*$", ".", put_right)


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

    def __init__(self, model: bool) -> None:
        self.model = model


class Unreached(BrainError):
    """Nobody answers at the address: a server at home that is off, or no network."""


class HarnessSession:
    """``key_file`` holds the key, if there is one; ``header`` is where the address wants it. ``unknown`` is shown if the model will not look things up,
    ``unchanged`` if it keeps saying that it has noted or deleted something and has not."""

    def __init__(self, persona: str, *, address: str, model: str, key_file: Path | None = None, header: str = "Authorization", earlier: str = "",
                 reminder: str = "", hub: str = "", notes: Callable[[], str] | None = None, unknown: str = "?",
                 unchanged: str = "?") -> None:
        if not allowed(address):
            raise BrainError("the address has to begin with https, or be in the home network")
        self._url, self._model, self._key_file, self._header = address.rstrip("/") + "/chat/completions", model, key_file, header
        self._unknown, self._unchanged, self._must_look, self._less = unknown, unchanged, False, 0
        self._system, self._reminder, self._hub, self._notes = persona, reminder, hub, notes
        self._talk: list[dict] = []             # questions and answers so far, without tools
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
        question = {"role": "user", "content": (f"{notes}\n\n" if notes else "") + text + self._reminder}
        messages = [{"role": "system", "content": self._system}, *self._talk, question]
        answer, usage, looked, sent_back = "", {}, False, 0
        self._must_look = bool(ABOUT_THE_DECK.search(text) or ABOUT_ITSELF.search(text) or _PLACE.search(text))
        if first := "game_trouble" if HANGS.search(text) else "deck_status" if STATE.search(text) else "":
            yield ToolUse(f"mcp__deck__{first}")
            told, _ = await self._use(first, "{}")
            with suppress(ValueError, AttributeError):          # the games stand in the persona already; a long list would be read anew every time
                told = json.dumps({name: value for name, value in json.loads(told).items() if name != "installed_games"}, ensure_ascii=False)
            messages += [{"role": "assistant", "content": None, "tool_calls": [{"id": "look", "type": "function", "function": {"name": first, "arguments": "{}"}}]},
                         {"role": "tool", "tool_call_id": "look", "content": told}]
            looked = True
        async with asyncio.timeout(TURN_TIMEOUT_S):
            for turn in range(ROUNDS):
                said, held, calls, wrong = "", "", {}, ""
                async for delta in self._stream(messages, last=turn == ROUNDS - 1):
                    usage = delta.get("usage") or usage
                    for call in delta.get("tool_calls") or []:
                        kept, what = calls.setdefault(call.get("index", 0), {"id": "", "name": "", "arguments": ""}), call.get("function") or {}
                        kept["id"], kept["name"] = call.get("id") or kept["id"], kept["name"] + (what.get("name") or "")
                        kept["arguments"] += what.get("arguments") or ""
                    held += delta.get("content") or ""
                    cut = max((m.end() for m in ENOUGH.finditer(held)), default=0)      # a value is judged with its unit, so whole sentences only
                    if cut and not wrong and not on_notes:      # there the whole answer is judged before a word is said
                        piece, held = held[:cut], held[cut:]
                        wrong = self._fault(piece, notes + text, looked, done)
                        if not wrong:
                            said += piece
                            yield Text(piece)
                if not wrong and held and not calls:
                    wrong = CLAIMED if on_notes and claimed(held, done) else self._fault(held, notes + text, looked, done)
                    if not wrong:
                        said += held
                        yield Text(held)
                answer += said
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
                    looked = True
                    continue
                if wrong and not said and sent_back < BACK:
                    log.warning("held back: %s", {LOOK: "a guessed value", CLAIMED: "a deed that was not done", AS_TEXT: "a tool call written as text"}.get(wrong, "foreign characters"))       # not the words: that would log what is said
                    sent_back += 1
                    messages.append({"role": "user", "content": wrong})
                    continue
                if wrong == CLAIMED and said:           # the claim is left out, and the bubble says how it is
                    rest = ("" if "</say>" in said else "</say>") + ("" if "<show>" in said else f"<show>{self._unchanged}</show><mood>neutral</mood>")
                    answer += rest
                    yield Text(rest)
                if wrong and not said:
                    answer = f"<say></say><show>{self._unchanged if on_notes and wrong in (CLAIMED, AS_TEXT) and not done else self._unknown}</show><mood>doubtful</mood>"
                    yield Text(answer)
                break
        self._talk = [*self._talk, {"role": "user", "content": text}, {"role": "assistant", "content": answer}][-2 * KEPT:]
        yield Done({"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")})

    async def close(self) -> None:
        tools, self._tools = self._tools, None
        if tools and tools.returncode is None:
            with suppress(ProcessLookupError):
                tools.terminate()
            await tools.wait()

    # -- internals --------------------------------------------------------
    def _fault(self, piece: str, known: str, looked: bool, done: set[str]) -> str:
        """What the model has to hear about this piece of its answer, or nothing if it may be said."""
        if _CALL.search(piece):
            return AS_TEXT
        if FOREIGN.search(piece) and not FOREIGN.search(known):
            return AGAIN
        if not done and not _WAS_IT.search(known) and any(NOTED.search(s) and not _NOT.search(s) for s in re.split(r"[.!?\n]|</?\w+>", piece)):
            return CLAIMED
        return LOOK if not looked and (self._must_look or guessed(piece, known)) else ""

    async def _stream(self, messages: list[dict], last: bool) -> AsyncIterator[dict]:
        """What the model sends, piece by piece. Leaving early closes the connection, which stops it."""
        body = {"model": self._model, "messages": messages, "stream": True, "max_completion_tokens" if "//api.openai.com/" in self._url else "max_tokens": LIMIT}
        if not last:                # in the last round it has to answer
            body["tools"] = self._offered
        while True:
            try:
                async for delta in self._send(body | LESS_THINKING[self._less]):
                    yield delta
                return
            except _Refused as no:              # said at once, before a word of the answer
                if self._less == len(LESS_THINKING) - 1:
                    raise (ModelGone if no.model else BrainError)("the address answers 400") from None
                self._less += 1

    async def _send(self, body: dict) -> AsyncIterator[dict]:
        headers = {"Content-Type": "application/json", "x-bf-passthrough-extra-params": "true"}     # Bifrost drops "thinking" without it; others ignore it
        if self._key_file:
            key = self._key_file.read_text().strip()
            headers[self._header] = f"Bearer {key}" if self._header == "Authorization" else key
        request = urllib.request.Request(self._url, json.dumps(body).encode(), headers)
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
                about_model = b"model" in exc.read(2000).lower()
                gone = exc.code == 404 or exc.code == 403 and about_model       # 429, for one, is only busy
                put(_Refused(about_model) if exc.code == 400 else (ModelGone if gone else BrainError)(f"the address answers {exc.code}"))
            except Exception as exc:
                put(Unreached(f"no answer: {type(exc).__name__}"))
        threading.Thread(target=pull, daemon=True).start()
        thinking = False
        try:
            while (piece := await queue.get()) is not None:
                if isinstance(piece, Exception):
                    raise piece
                delta = dict(((piece.get("choices") or [{}])[0]).get("delta") or {})
                content = delta.get("content") or ""        # some servers send the thoughts as text
                thinking = (thinking or "<think>" in content) and "</think>" not in content
                delta["content"] = "" if thinking or "<think>" in content else content.rpartition("</think>")[2]
                yield delta | {"usage": piece.get("usage")}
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
        return told, next((f"data:{c['mimeType']};base64,{c['data']}" for c in content if c["type"] == "image"), "")
