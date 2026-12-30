"""The Deck's body: eyes over the game, a back button to talk, microphone and speaker. Holds no dialog logic.

Usage: python -m deckotron.deck.body [--url ws://127.0.0.1:8770/ws]
Needs Gaming Mode and a running brain. Side effects: shows the eyes over the game while a dialog runs, records only while the
button is held, plays the answer. It changes no setting of the Deck.
"""
import argparse
import asyncio
import json
import logging
import math
import time
from contextlib import aclosing, suppress
from dataclasses import replace

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .. import protocol
from . import buttons
from .face import Glances, Pose, draw_bubble, draw_eyes, look_in, pose

log = logging.getLogger(__name__)
FPS, HOLD_S = 30, 0.25
EFFECT_S = 3            # fire and tears last as long as the voice and this much longer, then the picture stands still again
OFFER_S = 10           # after an answer: how long its button still takes something back


class Face:
    """What is on screen: state, mood and bubble. After a dialog bubble and eyes leave independently of each other."""

    def __init__(self) -> None:
        self.name, self.mood, self.heard, self.text, self.position = "idle", "neutral", "", "", "top-right"
        self.colour = "red"
        self.speaking, self.online = False, True
        self.keys: tuple = ()                               # (button, meaning) pairs under a question
        self.offer: tuple = ()                              # the same for something that can be taken back; leaves with the bubble or after OFFER_S
        self.bubble_stays, self.eyes_stay = 10.0, 0.0       # seconds; the eyes stay at least as long as the bubble
        self._since = 0.0                                   # when the state changed last
        self._rest = float("-inf")                          # since when nothing happens
        self._glances = Glances()
        self._longer = 0.0                                  # for steps that the user follows while the bubble shows them

    def settings(self, settings: dict) -> None:
        self.position = settings.get("position", self.position)
        self.colour = settings.get("color", self.colour)
        self.bubble_stays = float(settings.get("bubble", self.bubble_stays))
        eyes = settings.get("eyes", self.eyes_stay)
        self.eyes_stay = {"bubble": 0.0, "always": float("inf")}.get(eyes) if eyes in ("bubble", "always") else float(eyes)

    def state(self, name: str, now: float) -> None:
        if name == "idle":
            self._rest = now
        self.name, self.speaking, self._since = name, name == "speaking", now

    def bubble(self, heard: str | None, text: str | None, stays: float = 0) -> None:
        self._longer = stays
        self.heard = self.heard if heard is None else heard
        self.text = self.text if text is None else text

    def readable(self, now: float) -> bool:
        """Whether the bubble is shown."""
        return bool(self.heard or self.text) and (self.name != "idle" or now < self._rest + max(self.bubble_stays, self._longer))

    def offered(self, now: float) -> bool:
        return bool(self.offer) and self.readable(now) and (self.name != "idle" or now < self._rest + OFFER_S)

    def visible(self, now: float) -> bool:
        """Whether the eyes are shown. If not, the window is unmapped and the game has the screen to itself."""
        return self.name != "idle" or self.readable(now) or self.eyes_stay == float("inf") or now < self._rest + self.eyes_stay

    def pose(self, now: float) -> Pose:
        if self.name == "idle" and not self.readable(now):
            return (self._glances.at(now, self.position) or pose("idle")) if self.online else pose("offline")
        self._glances.forget()
        if self.name == "looking":
            return look_in(self.position)
        shows_mood = self.name in ("speaking", "idle") or (self.name == "asking" and self.mood != "neutral")       # the tour asks with a mood
        p = pose("answer" if shows_mood else self.name, self.mood)
        return replace(p, fire=0.0, tears=0.0) if self.name in ("idle", "asking") and now > self._since + EFFECT_S else p


class Body:
    def __init__(self, url: str, mic, speaker, face: Face) -> None:
        self._url, self.mic, self.speaker, self.face = url, mic, speaker, face
        self._ws, self._ui, self._turn, self._recording, self._ending = None, {}, 0, None, None
        self._settings, self.talk_button = None, "L5"
        self._meant: asyncio.Future | None = None       # becomes the number of the turn once the button was held long enough
        self._question: int | None = None       # the one that waits for Yes or No
        self._offer: int | None = None          # what the No button takes back while the bubble shows it

    @property
    def connected(self) -> bool:
        return self._ws is not None

    async def run(self) -> None:
        """Stay connected; wait a little longer after every failure."""
        wait = 0.2
        while True:
            try:
                async with connect(self._url, max_size=2**22, proxy=None) as ws:
                    await ws.send(protocol.encode("hello", v=protocol.VERSION, body="deck"))
                    async for raw in ws:
                        self._ws, wait = ws, 0.2
                        await self._receive(raw)
            except (OSError, WebSocketException, TimeoutError) as exc:
                log.info("no brain: %s", exc)
            finally:
                self._ws, self.face.online = None, False
                await self._quiet()
            await asyncio.sleep(wait)
            wait = min(wait * 2, 8)

    def touch(self) -> None:
        """The button is down, but it may only be a tap. The microphone needs up to 0.4 s to start, and the first sound was lost ("Starte" became
        "Karte"), so it starts now; what it hears is thrown away if it was a tap. Not while the voice is on: it would hear itself."""
        if self._ws and not self._recording and not self.face.speaking:
            self._meant = asyncio.get_running_loop().create_future()
            self._recording = asyncio.create_task(self._record(self._meant))

    async def untouch(self) -> None:
        """It was a tap."""
        await self._stop_recording()

    async def button(self, down: bool) -> None:
        now = time.monotonic()
        if down:
            early, meant = (self._recording, self._meant) if self._meant and not self._meant.done() else (None, None)
            if early:
                self._recording = None          # it goes on; only the voice is stopped
            await self._quiet()
            self._recording, self._meant = early, meant
            if not self._ws:
                await self._stop_recording()
                self.face.bubble("", self._ui.get("offline", ""))
                self.face.state("offline", now)
                return
            self._turn += 1
            self.face.bubble("", "")
            self.face.offer = ()
            self.face.state("listening", now)
            await self._send("press", turn=self._turn)
            if early:
                self._meant.set_result(self._turn)
            else:
                self._meant = asyncio.get_running_loop().create_future()
                self._meant.set_result(self._turn)
                self._recording = asyncio.create_task(self._record(self._meant))
        elif self._recording:
            await self._stop_recording()
            await self._send("release", turn=self._turn)
        elif self.face.name == "offline":
            self.face.state("idle", now)

    async def decide(self, name: str) -> None:
        """A button that means Yes or No, but only while something is being asked."""
        if self._question is not None and name in (pair := buttons.answers(self.talk_button)):
            question, self._question = self._question, None         # one press, one answer
            self.face.keys = ()
            await self._send("confirm", turn=self._turn, id=question, yes=name == pair[0])
        elif self._question is None and self.face.offered(time.monotonic()) and name == buttons.answers(self.talk_button)[1]:
            self.face.offer = ()
            await self._send("confirm", turn=self._turn, id=self._offer, yes=False)

    # -- internals --------------------------------------------------------
    async def _record(self, meant: asyncio.Future) -> None:
        """Nothing leaves this program before ``meant`` has the number of the turn."""
        early = b""
        async with aclosing(self.mic.record()) as blocks:
            async for pcm in blocks:
                early += pcm
                if meant.done():
                    await self._send_raw(protocol.audio_frame(meant.result(), early))
                    early = b""

    async def _stop_recording(self) -> None:
        task, self._recording, self._meant = self._recording, None, None
        if task:
            task.cancel()
            await asyncio.wait([task])

    async def _quiet(self) -> None:
        await self._stop_recording()
        if self._ending:
            self._ending.cancel()
        await self.speaker.stop()

    async def _finish(self, turn: int) -> None:
        await self.speaker.finish()
        await self._send("played", turn=turn)

    async def _receive(self, raw: str | bytes) -> None:
        if isinstance(raw, bytes):
            frame = protocol.decode(raw)
            if frame.turn == self._turn:
                await self.speaker.play(frame.pcm)
            return
        m = json.loads(raw)
        if m.get("turn", self._turn) != self._turn:
            return                                  # about an interrupted turn
        now = time.monotonic()
        match m["type"]:
            case "welcome":
                changed = self._settings is not None and self._settings != m.get("settings")
                self._ui, self._settings = m["ui"], m.get("settings")
                self.face.online = True
                self.face.settings(self._settings or {})
                self.talk_button = (self._settings or {}).get("button", self.talk_button)
                self.face.mood = "neutral"
                self.face.bubble("", self._ui.get("changed", "") if changed else "")    # show the new place at once
                self.face.state("idle", now)
            case "settings":        # changed by voice, in the middle of an answer
                self._settings = m["settings"]
                self.face.settings(self._settings)
            case "busy":
                await self._quiet()
                self.face.bubble("", self._ui.get("warming", ""))
                self.face.state("thinking", now)
            case "state":
                if m["state"] == "thinking":
                    self.face.mood = "neutral"
                if m["state"] != "asking":
                    self.face.keys, self._question = (), None
                self.face.state(m["state"], now)
            case "heard":
                self.face.bubble(m["text"], None)
            case "tool":
                self.face.bubble(None, self._ui.get("using_tool", ""))
            case "look":
                self.face.bubble(None, self._ui.get("looking", ""))
                self.face.state("looking", now)
            case "show":
                self.face.bubble(None, m["text"], m.get("stays", 0))
            case "hint":                            # stands alone, not under an older question
                self.face.bubble("", m["text"])
            case "offer":
                self._offer = m["id"]
                self.face.offer = ((buttons.shown(buttons.answers(self.talk_button)[1], self.talk_button), m["label"]),)
            case "ask":
                self.face.offer = ()
                yes, no = buttons.answers(self.talk_button)
                self.face.bubble(None, m["text"])
                self._question = m["id"]
                self.face.keys = tuple((buttons.shown(key, self.talk_button), word) for key, word in ((yes, m["yes"]), (no, m["no"])))
            case "mood":
                self.face.mood = m["mood"]
            case "speech":
                await self.speaker.start(m["rate"])
            case "speech_end":
                self._ending = asyncio.create_task(self._finish(m["turn"]))

    async def _send(self, kind: str, **values) -> None:
        await self._send_raw(protocol.encode(kind, **values))

    async def _send_raw(self, data: str | bytes) -> None:
        if self._ws:
            with suppress(WebSocketException):
                await self._ws.send(data)


async def draw(face: Face, overlay) -> None:
    """Move the eyes smoothly. Paint only what changed, and unmap the window while there is nothing to show."""
    current, blink_at, painted = pose("idle"), time.monotonic() + 3, None
    while True:
        now = time.monotonic()
        if not face.visible(now):
            overlay.hide()
            current, painted = pose("idle"), None
            await asyncio.sleep(0.03)
            continue
        overlay.show()
        current = current.towards(face.pose(now), 0.35)
        if now > blink_at + 0.13:
            blink_at = now + 3.6
        talk = round(0.5 + 0.5 * math.sin(now * 17), 2) if face.speaking else 0.0
        bubble = (face.heard, face.text, face.keys or (face.offer if face.offered(now) else ())) if face.readable(now) else ("", "", ())
        moving = round(now, 2) if max(current.fire, current.tears) > 0.02 else 0
        picture = (current.rounded(), face.position, face.colour, moving, now > blink_at, talk, not face.online or face.name == "offline", bubble)
        if picture != painted:
            painted = picture
            overlay.canvas.begin()
            draw_eyes(overlay.canvas, current, face.position, blink=now > blink_at, talk=talk,
                      grey=not face.online or face.name == "offline", colour=face.colour, now=now)
            draw_bubble(overlay.canvas, *bubble[:2], face.position, bubble[2])
            overlay.canvas.end()
            overlay.flush()
            await asyncio.sleep(1 / FPS)
        else:
            await asyncio.sleep(0.07)           # nothing moves: look less often, but fast enough for a blink


async def listen(body: Body, changes=buttons.changes) -> None:
    """A short tap does nothing, so the button stays usable for the game. Reopens the controller after sleep."""
    while True:
        holding, view = None, False
        try:
            async with aclosing(changes()) as events:
                async for name, down in events:
                    with_view, talk = buttons.split(body.talk_button)
                    if name == "View":
                        view = down
                    elif name == talk and not down:         # letting go always counts, whatever else is held
                        if holding and not holding.done():
                            holding.cancel()
                            await body.untouch()
                        elif holding:
                            await body.button(False)
                        holding = None
                    elif not down or (with_view and not view):
                        pass
                    elif name == talk:
                        async def press():
                            await asyncio.sleep(HOLD_S)
                            await body.button(True)
                        body.touch()
                        holding = asyncio.create_task(press())
                    else:
                        await body.decide(name)
        except OSError as exc:
            log.warning("controller: %s", exc)
            await asyncio.sleep(2)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="ws://127.0.0.1:8770/ws")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .overlay import Overlay
    from .sound import Microphone, Speaker
    overlay, face = Overlay(), Face()
    body = Body(args.url, Microphone(), Speaker(), face)
    try:
        await asyncio.gather(body.run(), draw(face, overlay), listen(body))
    finally:
        overlay.close()


if __name__ == "__main__":
    with suppress(KeyboardInterrupt):
        asyncio.run(main())
