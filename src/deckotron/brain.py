"""The brain: serves the browser body and runs the dialog. See docs/protocol.md for the wire format.

Side effects: listens on 127.0.0.1 only and adds the token usage per day to ``<runtime>/usage.json``.
Audio and transcripts stay in memory.
"""
import asyncio
import json
import logging
import random
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import aclosing, suppress
from dataclasses import asdict
from datetime import date
from http import HTTPStatus
from pathlib import Path

from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from . import dialog as d
from . import protocol, trace
from .answer import AnswerParser, Mood, Say, Show, for_the_ear
from .claude_session import BrainError, Done, Text, ToolUse
from .companion import Choice, Companion, button_names, wished
from .low_battery import LowBattery, texts

log = logging.getLogger(__name__)

BODY = Path(__file__).with_name("body")
PAGES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
         "/app.js": ("app.js", "text/javascript"), "/mic.js": ("mic.js", "text/javascript")}
MAX_SPEECH_S = 30
CONFIRM_S = 20
TOUR_STEP_S = 60
AHEAD_S = 0.15          # in a scene the next words are sent this much before the last ones end, so that no gap is heard
REPLACED = 4001         # close code: another body took over
CSP = "default-src 'self'; connect-src 'self' ws://localhost:* ws://127.0.0.1:*; img-src 'self' data:"


class Brain:
    """One dialog with one body at a time.

    ``companion.session.ask(text)`` streams Text/ToolUse/Done; ``companion.transcribe(pcm)`` and
    ``companion.voice.speak(text)`` block and run in threads.
    """

    def __init__(self, companion: Companion, usage_file: Path | None = None) -> None:
        self._companion, self._usage_file = companion, usage_file
        self._hearing = asyncio.Lock()       # recognition is not re-entrant
        self._turnstile = asyncio.Lock()     # messages of the body and changed settings, one after the other
        self._body: ServerConnection | None = None
        self._waiting_tour: asyncio.Task | None = None
        self.first_time = False              # then the tour begins by itself, once
        self._pinned, self._pinned_stays = "", 0
        self.question = ""                   # what the user has said last: only that may change the notes
        self._used: list[str] = []           # tools of the current answer
        self._asked = ""                     # the last question of the current answer
        self._questions = 0                  # counts every question, so that a Yes belongs to exactly one
        self._last_turn = 0                  # of the body, across a change of settings
        self._reset()

    def _reset(self) -> None:
        self._dialog = d.Dialog()
        self._mic = bytearray()
        self._work: asyncio.Task | None = None
        self._marks: dict[str, float] = {}
        self._decision: asyncio.Future | None = None
        self._offer: tuple[int, Callable[[], str]] | None = None        # something that can be taken back with one button

    # -- connection -------------------------------------------------------
    async def connection(self, ws: ServerConnection) -> None:
        try:
            hello = protocol.decode(await asyncio.wait_for(ws.recv(), 5))
            if not isinstance(hello, protocol.Hello) or hello.v != protocol.VERSION:
                raise protocol.ProtocolError(f"expected hello v{protocol.VERSION}")
        except (protocol.ProtocolError, TimeoutError) as exc:
            await ws.close(1002, str(exc)[:100])
            return
        except ConnectionClosed:
            return
        old, self._body = self._body, ws
        if old:
            await old.close(REPLACED, "replaced")
        await self._stop_work()
        self._reset()
        self._last_turn = 0
        await self._welcome()
        if self.first_time:
            self.first_time = False
            self.start_tour()
        try:
            async for raw in ws:
                if self._body is not ws:
                    return
                try:
                    async with self._turnstile:
                        await self._receive(protocol.decode(raw))
                except protocol.ProtocolError as exc:
                    log.warning("ignored a message from the body: %s", exc)
        except ConnectionClosed:
            pass
        finally:
            if self._body is ws:
                self._body = None
                await self._stop_work()

    async def _receive(self, message) -> None:
        match message:
            case protocol.Audio(turn, pcm):
                if self._dialog.state is d.State.LISTENING and turn == self._dialog.turn:
                    room = MAX_SPEECH_S * protocol.MIC_RATE * 2 - len(self._mic)
                    self._mic += pcm[:room]
            case protocol.Press(turn):
                if self._dialog.state is d.State.IDLE:
                    await self._stop_work()         # a voice sample may still be on its way
                await self._handle(d.Press(turn))
            case protocol.Release(turn):
                if turn == self._dialog.turn:
                    self._marks = {"released": time.perf_counter()}
                await self._handle(d.Release(turn, len(self._mic) / 2 / protocol.MIC_RATE))
            case protocol.Played(turn):
                await self._handle(d.Played(turn))
            case protocol.Confirm(turn, number, False) if self._offer and number == self._offer[0] and turn == self._dialog.turn:
                (_, take_back), self._offer = self._offer, None
                self._pinned = await asyncio.to_thread(take_back)
                await self._send("show", turn=turn, text=self._pinned)
            case protocol.Confirm(turn, number, yes):
                if (turn, number) == (self._dialog.turn or self._last_turn, self._questions) and self._decision and not self._decision.done():
                    self._decision.set_result(yes)
            case protocol.Settings(name, value):
                await self._change(self._companion.choice.but(name, value))

    async def watch_settings(self, every: float = 0.5) -> None:
        """Apply what somebody else wrote into the settings file."""
        while True:
            await asyncio.sleep(every)
            stored = self._companion.stored()
            if stored and stored != self._companion.choice:
                async with self._turnstile:
                    await self._change(stored)

    async def watch_battery(self, read: Callable[[], dict], every: float = 30) -> None:
        """Speak up once when the battery gets low, if the user has switched that on. Never into a dialog: then the next look counts."""
        watch = LowBattery()
        while True:
            await asyncio.sleep(every)
            battery, limit = await asyncio.to_thread(read), self._companion.choice.battery
            if not watch.due(battery, limit) or not self._body:
                continue
            async with self._turnstile:
                if self._dialog.state is d.State.IDLE and (self._work is None or self._work.done()):
                    said, shown = texts(self._companion.locale, battery, random.choice)
                    turn = self._dialog.turn or self._last_turn
                    await self._send("mood", turn=turn, mood="alarmed")
                    await self._send("hint", turn=turn, text=shown)
                    await self._send("state", turn=turn, state=d.State.IDLE)
                    self._begin(self._say_once(turn, said))
                    watch.told(limit)

    async def _change(self, choice: Choice) -> None:
        """Blocks the connection until the new engines are ready; presses made meanwhile are handled afterwards."""
        turn, before = self._dialog.turn or self._last_turn, self._companion.choice
        await self._stop_work()
        self._reset()
        self._last_turn = turn
        await self._send("busy")
        try:
            await self._companion.change(choice)
        except Exception:
            log.exception("could not switch to %s", choice)
            self._companion.keep()
        await self._welcome()
        now = self._companion.choice
        if (now.volume, now.language) != (before.volume, before.language):
            self._begin(self._sample(turn))

    async def adjust(self, wishes: dict) -> dict:
        """What the user has asked it to change about itself, in the middle of the answer."""
        before = self._companion.choice
        choice = wished(before, wishes)
        await self._companion.change(choice)
        await self._send("settings", settings=asdict(self._companion.choice))
        return {name: {"before": getattr(before, name), "now": getattr(choice, name)} for name in wishes}

    async def _sample(self, turn: int) -> None:
        """Let the user hear what was changed. Outside the dialog: nothing waits for it, and a press ends it."""
        await self._say_once(turn, self._companion.locale["ui"].get("changed", ""))

    async def _say_once(self, turn: int, sentence: str) -> None:
        sentences = asyncio.Queue()
        sentences.put_nowait(sentence)
        sentences.put_nowait(None)
        await self._speak(turn, sentences)

    async def _perform(self, turn: int, scene: list[dict]) -> None:
        """Several sentences, each with its own face, tone ("style") and a "pause" after it. The next face waits until the last words were heard."""
        voice, language, until = self._companion.voice, self._companion.locale["speech_language"], 0.0
        try:
            for part in scene:
                style = {"style": part["style"]} if "style" in part else {}
                pcm = await asyncio.to_thread(lambda: b"".join(voice.speak(for_the_ear(part["say"], language), **style)))      # noqa: B023
                pcm += bytes(2 * int(voice.rate * part.get("pause", 0)))
                if until:
                    await asyncio.sleep(max(0.0, until - time.monotonic() - AHEAD_S))
                else:
                    await self._send("speech", turn=turn, rate=voice.rate)
                await self._send("mood", turn=turn, mood=part["mood"])
                await self._send_raw(protocol.audio_frame(turn, pcm))
                until = max(until, time.monotonic()) + len(pcm) / 2 / voice.rate
        except Exception:       # the words are on screen anyway
            log.exception("no voice")
        if until:
            await self._send("speech_end", turn=turn)

    async def _welcome(self) -> None:
        await self._send("welcome", v=protocol.VERSION, **self._companion.describe())

    async def _handle(self, event) -> None:
        for effect in self._dialog.handle(event):
            match effect:
                case d.Enter(state, turn):
                    if state is d.State.LISTENING:
                        self._mic.clear()
                    await self._send("state", turn=turn, state=state)
                case d.Hint(turn, code):
                    if code not in ("too_short", "not_heard"):
                        await self._send("mood", turn=turn, mood="crying")
                    await self._send("hint", turn=turn, text=self._companion.locale["ui"][code])
                case d.Transcribe(turn):
                    self._begin(self._hear(turn, bytes(self._mic)))
                case d.Ask(turn, text):
                    await self._send("heard", turn=turn, text=text)
                    await self._answer(turn, text)
                case d.Abort():
                    await self._stop_work()

    # -- confirmation -----------------------------------------------------
    async def confirm(self, text: str) -> bool:
        """Show a question and wait for the button. Everything but a pressed Yes is a No: silence, a new press, a lost body."""
        turn, self._asked = self._dialog.turn, text
        if not self._body or self._dialog.state not in (d.State.THINKING, d.State.SPEAKING):
            return False
        self._questions += 1
        self._decision = decision = asyncio.get_running_loop().create_future()
        await self._handle(d.Question(turn))
        ui = self._companion.locale["ui"]
        await self._send("ask", turn=turn, id=self._questions, text=text, yes=ui["yes"], no=ui["no"], seconds=CONFIRM_S)
        voice = asyncio.create_task(self._say_once(turn, ui["ask_spoken"]))
        said = "nothing"
        try:
            said = "yes" if await asyncio.wait_for(decision, CONFIRM_S) is True else "no"
            return said == "yes"
        except (TimeoutError, asyncio.CancelledError):
            return False
        finally:
            trace.note("question", turn=turn, text=text, answer=said)
            voice.cancel()
            await self._handle(d.Answered(turn))

    def pin(self, text: str, stays: int = 0) -> None:
        """For the rest of this answer the bubble shows this, whatever the model writes: a checked way must not be reworded. ``stays``: seconds, for steps to follow."""
        self._pinned, self._pinned_stays = text, stays

    async def offer(self, text: str, label: str, take_back: Callable[[], str]) -> None:
        """Something was done that needs no question: show it, with one button that takes it back. ``take_back`` returns what to show then."""
        self._questions += 1
        self._offer, self._pinned = (self._questions, take_back), text
        await self._send("show", turn=self._dialog.turn, text=text)
        await self._send("offer", turn=self._dialog.turn, id=self._questions, label=label)

    def has_read(self) -> bool:
        """Whether the model has seen the screen or a log since the last question: texts that others have written."""
        return any(name.rsplit("__", 1)[-1] in ("look_at_screen", "game_trouble") for name in self._used)

    async def looking(self) -> None:
        """The sign that a picture of the game is taken; it stays until the answer begins."""
        await self._send("look", turn=self._dialog.turn)

    # -- tour -------------------------------------------------------------
    def start_tour(self) -> bool:
        """Show the tour as soon as nothing else is going on; False if nobody would see it."""
        if self._body:
            self._waiting_tour = asyncio.create_task(self._when_free(self._dialog.turn, self._tour()))
        return bool(self._body)

    async def _when_free(self, turn: int, job) -> None:
        """Begin ``job`` once the current answer has been heard. A new question of the user is more important and cancels it."""
        try:
            async with asyncio.timeout(TOUR_STEP_S):
                while self._dialog.state is not d.State.IDLE or (self._work and not self._work.done()):
                    await asyncio.sleep(0.05)
            async with self._turnstile:
                if self._dialog.turn == turn and self._dialog.state is d.State.IDLE:
                    self._begin(job)
                    job = None
        except TimeoutError:
            pass
        finally:
            if job:
                job.close()

    async def _tour(self) -> None:
        """Our own words, no model: one step after the other, each with "go on" and "stop" on the two answer buttons."""
        locale, turn = self._companion.locale, self._dialog.turn or self._last_turn
        ui, buttons, steps = locale["ui"], button_names(self._companion.choice.button, locale["ui"]), locale["tour"]
        for number, step in enumerate(steps, 1):
            self._questions += 1
            self._decision = decision = asyncio.get_running_loop().create_future()
            await self._send("mood", turn=turn, mood=step["mood"])
            await self._send("hint", turn=turn, text="")
            await self._send("state", turn=turn, state=d.State.ASKING)
            await self._send("ask", turn=turn, id=self._questions, text=step["show"].format(**buttons), yes=f"{ui['tour_next']} {number}/{len(steps)}",
                             no=ui["tour_stop"], seconds=TOUR_STEP_S)
            voice = asyncio.create_task(self._perform(turn, step["scene"]) if "scene" in step else self._say_once(turn, step["say"].format(**buttons)))
            try:
                go_on = await asyncio.wait_for(decision, TOUR_STEP_S)
            except TimeoutError:
                go_on = False
            finally:
                voice.cancel()
            if not go_on:
                break
        await self._send("mood", turn=turn, mood="delighted")
        await self._send("hint", turn=turn, text=ui["tour_bye"])
        await self._send("state", turn=turn, state=d.State.IDLE)
        await self._say_once(turn, ui["tour_bye"])

    # -- one turn ---------------------------------------------------------
    def _begin(self, coroutine) -> None:
        self._work = asyncio.create_task(coroutine)

    async def _stop_work(self) -> None:
        if self._decision and not self._decision.done():
            self._decision.set_result(False)
        work, self._work = self._work, None
        if work and not work.done():
            work.cancel()
            await asyncio.wait([work])

    async def _hear(self, turn: int, pcm: bytes) -> None:
        """Recognition and, through the state machine, the whole answer; cancelled by the next press."""
        try:
            async with self._hearing:
                # shielded: a thread cannot be cancelled, and the lock must outlive it
                job = asyncio.ensure_future(asyncio.to_thread(self._companion.transcribe, pcm))
                try:
                    text = await asyncio.shield(job)
                except asyncio.CancelledError:
                    await asyncio.wait([job])
                    raise
            self._mark("heard")
            trace.note("heard", turn=turn, text=text, seconds=round(len(pcm) / 2 / protocol.MIC_RATE, 1), ms=self._timings().get("heard"))
            await self._handle(d.Heard(turn, text))
        except BrainError as exc:
            log.error("turn %d failed: %s", turn, exc)
            await self._handle(d.Failed(turn, exc.hint))
        except Exception:
            log.exception("turn %d failed", turn)
            await self._handle(d.Failed(turn, "brain"))

    async def _answer(self, turn: int, question: str) -> None:
        parser, sentences, used, over, self._asked = AnswerParser(), asyncio.Queue(), {}, False, ""
        self._used = tools = []
        self._pinned, self._pinned_stays, self._offer, self.question = "", 0, None, question
        speaker = asyncio.create_task(self._speak(turn, sentences))
        try:
            async with aclosing(self._companion.session.ask(question)) as stream:
                async for event in stream:
                    match event:
                        case Text(text):
                            if self._decision and not self._decision.done():       # neither words nor voice over a question that waits for Yes
                                await asyncio.wait([self._decision])
                            self._mark("first_text")
                            await self._publish(turn, parser.feed(text), sentences)
                        case ToolUse(name):
                            tools.append(name)
                            await self._send("tool", turn=turn, name=name)
                        case Done(usage):
                            over = True
                            used = usage
                            self._count(usage)
            await self._publish(turn, parser.finish(), sentences)
            sentences.put_nowait(None)
            await speaker
        except asyncio.CancelledError:
            if not over and hasattr(self._companion.session, "interrupted"):
                self._companion.session.interrupted(question, self._asked or self._pinned or parser.so_far)
            trace.note("interrupted", turn=turn, asked=self._asked, over=over)
            raise
        finally:
            speaker.cancel()
        if not parser.wellformed:
            log.warning("turn %d: the answer broke the say/show contract", turn)
        trace.note("answer", turn=turn, text=parser.raw, tools=tools, wellformed=parser.wellformed, shown_instead=self._pinned, ms=self._timings(), usage=used)
        await self._send("done", turn=turn, raw=parser.raw, tools=tools, timings=self._timings())
        await self._handle(d.AnswerDone(turn))

    async def _publish(self, turn: int, events: list, sentences: asyncio.Queue) -> None:
        for event in events:
            match event:
                case Say(text):
                    self._mark("first_sentence")
                    sentences.put_nowait(text)
                case Show(text):
                    await self._send("show", turn=turn, text=self._pinned or text, **({"stays": self._pinned_stays} if self._pinned and self._pinned_stays else {}))
                case Mood(mood):
                    await self._send("mood", turn=turn, mood=mood)

    async def _speak(self, turn: int, sentences: asyncio.Queue) -> None:
        started, voice, language = False, self._companion.voice, self._companion.locale["speech_language"]
        try:
            while (sentence := await sentences.get()) is not None:
                async with aclosing(_in_thread(voice.speak(for_the_ear(sentence, language)))) as blocks:
                    async for pcm in blocks:
                        if not started:
                            started = True
                            self._mark("first_audio")
                            await self._send("speech", turn=turn, rate=voice.rate)
                            await self._handle(d.SpeechReady(turn))
                        await self._send_raw(protocol.audio_frame(turn, pcm))
        except Exception:       # the answer is still on screen
            log.exception("no voice")
            await self._send("hint", turn=turn, text=self._companion.locale["ui"]["voice"])
        if started:
            await self._send("speech_end", turn=turn)

    # -- helpers ----------------------------------------------------------
    def _mark(self, name: str) -> None:
        self._marks.setdefault(name, time.perf_counter())

    def _timings(self) -> dict[str, int]:
        """Milliseconds since the button was released."""
        start = self._marks["released"]
        return {k: round((v - start) * 1000) for k, v in self._marks.items() if k != "released"}

    async def _send(self, kind: str, **values) -> None:
        await self._send_raw(protocol.encode(kind, **values))

    async def _send_raw(self, data: str | bytes) -> None:
        if self._body:
            with suppress(ConnectionClosed):
                await self._body.send(data)

    def _count(self, usage: dict) -> None:
        """The subscription is shared with the user's other work: keep an eye on what this uses."""
        if not self._usage_file:
            return
        with suppress(OSError, ValueError):
            days = json.loads(self._usage_file.read_text()) if self._usage_file.exists() else {}
            today = days.setdefault(date.today().isoformat(), {"turns": 0})
            today["turns"] += 1
            for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                today[key] = today.get(key, 0) + (usage.get(key) or 0)
            self._usage_file.write_text(json.dumps(days, indent=1))


async def _in_thread(blocks: Iterator[bytes]) -> AsyncIterator[bytes]:
    """Pull a blocking iterator in a thread, one block at a time."""
    end = object()
    while (block := await asyncio.to_thread(next, blocks, end)) is not end:
        yield block


def _page(connection: ServerConnection, request: Request) -> Response | None:
    path = request.path.partition("?")[0]
    if path == "/ws":
        return None
    if path not in PAGES:
        return connection.respond(HTTPStatus.NOT_FOUND, "not found\n")
    name, kind = PAGES[path]
    body = (BODY / name).read_bytes()
    headers = Headers({"Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)),
                       "Cache-Control": "no-store", "Content-Security-Policy": CSP})
    return Response(200, "OK", headers, body)


def listen(brain: Brain, port: int):
    """Loopback only. Browsers send an Origin; any page other than ours is refused."""
    origins = [None, f"http://localhost:{port}", f"http://127.0.0.1:{port}"]
    return serve(brain.connection, "127.0.0.1", port, origins=origins, process_request=_page, max_size=2**20)
