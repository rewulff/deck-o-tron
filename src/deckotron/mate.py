"""What Deck-o-Tron may change, and how: look freely, change only after a button press, always with a way back.

The rules live here, away from model and Steam. The model proposes; the question the user confirms is written by us, not by the model;
the "hands" (the Decky plugin, which can talk to Steam) carry it out; and what is reported back is what was read afterwards.
"""
import asyncio
import base64
import difflib
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path

from . import trace
from .deck.trouble import harmless
from .memory import ASKED, LENGTH, Memory, is_secret, same_subject, tidy

log = logging.getLogger(__name__)

FRAME_RATES = range(15, 61)
WATTS = range(5, 16)            # Steam allows 3, but then the Deck can become too slow to turn it back
HANDS_TIMEOUT_S = 10
START_WAIT_S = 8
EYES_WAIT_S = 10       # right after waking up the eyes need some seconds to connect
STOP_WAIT_S = 20        # the picture is gone long before Steam calls a game closed
REMEDIES = {"disable_vkbasalt": "Decky LSFG-VK"}           # in which plugin the steps are
STEPS_STAY_S = 120       # a bubble with steps to follow in a menu
TRY_WAIT_S, TRY_GOOD_S = 40, 15        # for a try without add-ons: until it starts and ends, and how long it has to run to count
GUIDE = json.loads(Path(__file__).with_name("guide.json").read_text(encoding="utf-8"))      # made and checked by scripts/guide.py
# Launch options of our own. Both add-ons are loaded for every game of the Deck, whatever it is started with, unless this is set (their layer files, 2026-12-30):
# leaving out "~/.lsfg" only leaves out the settings, LSFG-VK stays.
INSTEAD = {"disable_vkbasalt": "DISABLE_VKBASALT=1 %command%", "disable_lsfg": "DISABLE_LSFGVK=1 %command%"}
KEPT = ("frame_rate", "unlimited", "tdp_on", "tdp")


class Refused(Exception):
    """Something that will not happen, with the reason for the model."""


class NoHands:
    async def do(self, action: str, **values) -> dict:
        raise Refused("the Decky plugin of Deck-o-Tron is not connected, so nothing can be changed. The user can install or update it")


class PretendHands:
    """For development away from a Deck: remembers what it was told."""

    def __init__(self) -> None:
        self.started: str | None = None
        self.opened: str | None = None
        self.options = {}                       # app id to launch options
        self.state = {"game": "Hades", "profile": False, "frame_rate": 60, "unlimited": False, "tdp_on": False, "tdp": 15}

    async def do(self, action: str, **values) -> dict:
        if action == "apply":
            self.state |= values
        if action == "start":
            self.started = values["game_id"]
        if action == "launch_options":
            if "wanted" in values:
                self.options[values["appid"]] = values["wanted"]
            return {"options": self.options.get(values["appid"], "")}
        if action == "open":
            self.opened = values["page"]
        if action == "stop":
            self.state["game"] = None
        if action == "plugins":
            return {"names": ["Deck-o-Tron", "Decky LSFG-VK", "Games Prefix Manager", "MagicPods", "PowerTools", "Notebook", "Storage Cleaner", "ProtonDB Badges", "vibrantDeck"]}
        if action == "open_plugin":
            self.opened = values["name"]
        return dict(self.state)


class NoScreen:
    """Where there is no game to look at, such as the development machine."""

    def game(self) -> str | None:
        return None


def target(state: dict, frame_rate=None, tdp_watts=None) -> dict:
    """The state after a wish, or Refused if it is out of bounds."""
    wanted = {key: state[key] for key in KEPT}
    if frame_rate is None and tdp_watts is None:
        raise Refused("nothing to change was given")
    if frame_rate == "unlimited":
        wanted["unlimited"] = True
    elif frame_rate is not None:
        if type(frame_rate) is not int or frame_rate not in FRAME_RATES:
            raise Refused(f"frame_rate must be {FRAME_RATES[0]} to {FRAME_RATES[-1]} or 'unlimited'")
        wanted |= {"frame_rate": frame_rate, "unlimited": False}
    if tdp_watts == "off":
        wanted["tdp_on"] = False
    elif tdp_watts is not None:
        if type(tdp_watts) is not int or tdp_watts not in WATTS:
            raise Refused(f"tdp_watts must be {WATTS[0]} to {WATTS[-1]} or 'off'")
        wanted |= {"tdp": tdp_watts, "tdp_on": True}
    return wanted


def question(before: dict, after: dict, ui: dict, game: str) -> str:
    """What the user is asked, in plain words."""
    parts = []
    if (before["unlimited"], before["frame_rate"]) != (after["unlimited"], after["frame_rate"]):
        parts.append(ui["ask_unlimited"] if after["unlimited"] else ui["ask_frame_rate"].format(new=after["frame_rate"]))
    if (before["tdp_on"], before["tdp"]) != (after["tdp_on"], after["tdp"]) and (before["tdp_on"] or after["tdp_on"]):
        parts.append(ui["ask_tdp"].format(new=after["tdp"]) if after["tdp_on"] else ui["ask_tdp_off"])
    asked = ui["ask"].format(changes=ui["ask_and"].join(parts), game=game) if parts else ""
    return asked[:1].upper() + asked[1:]


def summary(state: dict) -> dict:
    """The state in words the model can pass on."""
    return {"game": state["game"], "frame_rate": "unlimited" if state["unlimited"] else state["frame_rate"],
            "tdp_watts": state["tdp"] if state["tdp_on"] else "off"}


def plain(name: str) -> str:
    """A title as one would say it: no trademark signs, punctuation or case."""
    return " ".join(re.sub(r"[^\w\s]|_", " ", name.casefold()).split())


def find_game(name: str, library: dict[int, str]) -> tuple[int, str]:
    """The installed game with this title, or Refused with the closest ones. Never a guess: titles differ by one digit."""
    titles = {}
    for appid, title in sorted(library.items(), reverse=True):      # Steam's own ids are small and win over added shortcuts
        titles[plain(title)] = appid, title
    if plain(name) in titles:
        return titles[plain(name)]
    close = [titles[key][1] for key in difflib.get_close_matches(plain(name), titles, 3, 0.5)]
    raise Refused(f"no installed game is called {name!r}" + (f"; closest: {', '.join(close)}" if close else ""))


def game_id(appid: int) -> str:
    """Steam's 64-bit id for starting. Shortcuts to other programs have large numbers and a mark of their own."""
    return str(appid << 32 | 0x02000000 if appid >= 1 << 31 else appid)


def several(notes: list[dict]) -> str:
    """Notes for the bubble. What does not fit is counted, never left out in silence."""
    shown = [n["text"] for n in notes[:3]]
    return " / ".join(shown) + (f" (+{len(notes) - 3})" if len(notes) > 3 else "")


class Mate:
    """``confirm(text)`` asks the user and returns True only for a pressed Yes. ``ui()`` gives the strings in the current language."""

    def __init__(self, confirm: Callable[[str], Awaitable[bool]], ui: Callable[[], dict], hands=None,
                 library: Callable[[], dict[int, str]] = dict, language: Callable[[], str] = lambda: "en-US",
                 pin: Callable[..., None] = lambda text, stays=0: None, tour: Callable[[], bool] = lambda: False,
                 screen=None, may_look: Callable[[], str] = lambda: "ask", looking: Callable[[], Awaitable[None]] | None = None,
                 sessions: Callable[[int], list] = lambda appid: [], notes: Path | None = None,
                 memory: Memory | None = None, heard: Callable[[], str] = lambda: "", has_read: Callable[[], bool] = lambda: False,
                 offer: Callable[[str, str, Callable[[], str]], Awaitable[None]] | None = None,
                 adjust: Callable[[dict], Awaitable[dict]] | None = None, running: Callable[[], dict[int, str]] = dict,
                 does: Callable[[int], dict] = lambda appid: {}) -> None:
        """``pin(text)`` puts a checked text into the bubble in place of the model's. ``looking()`` shows the user that a picture is taken.
        ``heard()`` is what the user has just said; ``has_read()`` tells whether a foreign text came in since then; ``offer(text, label, take_back)`` shows what was done, with a button that takes it back.
        ``adjust(wishes)`` changes the companion's own settings. ``running()`` are the games
        Steam has started, also one without a picture; ``does(appid)`` watches one for some seconds."""
        self._memory, self._heard, self._offer, self._has_read = memory, heard, offer, has_read
        self._adjust, self._running, self._does = adjust, running, does
        self._sessions, self._notes = sessions, notes       # when a game ran; a file for launch options that are taken away
        self._screen, self._may_look, self._looking = screen or NoScreen(), may_look, looking
        self._confirm, self._ui, self.hands, self._library = confirm, ui, hands or NoHands(), library
        self._language, self._pin, self._tour = language, pin, tour
        self._undo: list[tuple[str, dict]] = []
        self._one = asyncio.Lock()          # one question at a time

    async def answer(self, request: dict) -> dict:
        """A tool call: always an answer, never an exception."""
        actions = {"performance": self.performance, "change_performance": self.change, "undo": self.undo, "start_game": self.start,
                   "stop_game": self.stop, "show_place": self.show, "adjust": self.adjust, "decky_plugin": self.decky_plugin,
                   "start_tour": self.tour, "look": self.look,
                   "launch_options": self.launch_options, "remember": self.remember, "forget": self.forget}
        try:
            action = actions.get(request.pop("do", None))
            if not action:
                raise Refused("unknown action")
            return await action(**request)
        except Refused as no:
            log.info("not done: %s", no)
            return {"done": False, "reason": str(no)}
        except TypeError:
            return {"done": False, "reason": "wrong arguments"}
        except Exception:
            log.exception("action failed")
            return {"done": False, "reason": "it did not work, and it is unknown whether anything changed"}

    # -- memory: no question before it, because the user has just asked for it; a button takes it back
    async def remember(self, text: str, about: str = "user", instead_of: list | None = None) -> dict:
        memory, ui = self._notebook(), self._ui()
        if is_secret(text) or is_secret(self._heard()):          # the model often leaves out what it is a password for
            raise Refused("this is a password or PIN of an account, and notes are no place for it: they are plain text. Say so; nothing was noted")
        game = await asyncio.to_thread(self._screen.game) if about == "game" else None
        if game and text.casefold().startswith(game.casefold()):         # the game is noted anyway
            text = text[len(game):].lstrip(" :,-–") or text
        old = [n for n in await asyncio.to_thread(memory.notes) if n["id"] in (instead_of or []) and n["game"] == game]
        other, old = [n for n in old if not same_subject(n["text"], text)], [n for n in old if same_subject(n["text"], text)]          # a note about something else is no correction: both stay
        replaced = " " + ui["note_instead"].format(text=several(old)) if old else ""
        if not await self._wanted("remember", ui["ask_replace" if old else "ask_note"].format(text=tidy(text)[:LENGTH], old=several(old))):
            raise Refused("the user did not want it noted")
        try:
            note = await asyncio.to_thread(memory.add, text, game, [n["id"] for n in old])
        except ValueError as no:
            raise Refused(str(no)) from None

        def take_back() -> str:
            memory.put_back(old, without=[note["id"]])
            return ui["note_dropped"]
        shown = (ui["noted_game"].format(game=game) if game else ui["noted"]) + " " + note["text"] + replaced
        if self._offer:
            await self._offer(shown, ui["note_undo"], take_back)
        stays = {"still_noted": [n["text"] for n in other], "hint": "that is about something else, so it was not replaced; if the user wants it gone, call forget"} if other else {}
        return {"done": True, "noted": note["text"], "about": game or "the user", "note": "the bubble shows it already; answer in one short sentence"} | stays

    async def forget(self, ids: list) -> dict:
        memory, ui = self._notebook(), self._ui()
        ids = [i for i in ids if type(i) is int]
        going = [n for n in await asyncio.to_thread(memory.notes) if n["id"] in ids]
        if going and not await self._wanted("forget", ui["ask_forget"].format(text=several(going))):
            raise Refused("the user wants to keep it")
        gone = await asyncio.to_thread(memory.forget, ids)
        if not gone:
            raise Refused("there is no such note")

        def take_back() -> str:
            memory.put_back(gone)
            return ui["note_kept"]
        if self._offer:
            await self._offer(ui["forgotten"] + " " + several(gone), ui["note_undo"], take_back)
        return {"done": True, "forgotten": [n["text"] for n in gone], "note": "the bubble shows it already; answer in one short sentence"}

    def _notebook(self) -> Memory:
        if not self._memory:
            raise Refused("there is no memory here")
        return self._memory

    async def _wanted(self, what: str, question: str) -> bool:
        """Whether the user's own last sentence asks for this, or a pressed Yes does. What the model has read somewhere is neither."""
        if ASKED[what].search(self._heard()) and not self._has_read():
            return True
        async with self._one:
            return await self._confirm(question)

    async def look(self) -> dict:
        """One picture of the game for the model. It leaves the Deck, so the user is asked, unless they have switched that off."""
        allowed = self._may_look()
        if allowed == "no":
            raise Refused("the user has switched looking off in the Deck-o-Tron menu (Hinschauen, Look at game)")
        async with self._one:
            game = await asyncio.to_thread(self._screen.game)
            if not game:
                raise Refused("no game is in front, and Steam's own pages are never looked at")
            if allowed != "yes" and not await self._confirm(self._ui()["ask_look"].format(game=game)):
                raise Refused("the user did not allow a look; help without it or ask what they see")
            if await asyncio.to_thread(self._screen.game) != game:
                raise Refused(f"{game} is no longer in front, so there was no look")
            if self._looking:
                await self._looking()
            try:
                picture, kind = await self._screen.take()
            except (OSError, TimeoutError) as exc:
                log.warning("no picture: %r", exc)
                raise Refused("the picture could not be taken") from None
            return {"done": True, "game": game, "image": base64.b64encode(picture).decode(), "type": kind}

    async def tour(self) -> dict:
        """Changes nothing, so nobody has to confirm it; every step can be left with a button."""
        until = time.monotonic() + EYES_WAIT_S
        while not self._tour():
            if time.monotonic() >= until:
                raise Refused("nobody would see it: the eyes are not there")
            await asyncio.sleep(0.2)
        return {"done": True, "note": "the tour starts by itself after your answer; say one short sentence and do not explain anything yourself"}

    async def performance(self) -> dict:
        return summary(await self.hands.do("read"))

    async def change(self, frame_rate=None, tdp_watts=None) -> dict:
        async with self._one:
            before = await self._playing()
            after = target(before, frame_rate, tdp_watts)
            asked = question(before, after, self._ui(), before["game"])
            if not asked:
                return {"done": True, "note": "it was already set like this", "now": summary(before)}
            done = await self._carry_out(asked, after | {"profile": True}, before["game"])
            if done["done"]:
                self._undo.append((before["game"], {key: before[key] for key in (*KEPT, "profile")}))
                done["note"] = f"applies only to {before['game']}; the user can have it undone"
            return done

    # -- launch options: add-ons such as frame generation are started this way, and a broken one keeps the game from starting
    def _noted(self) -> dict:
        with suppress(OSError, ValueError, AttributeError):
            return json.loads(self._notes.read_text(encoding="utf-8"))
        return {}

    def _note(self, appid: int, title: str = "", options: str = "", why: str = "", instead: str = "") -> None:
        """On disk before anything is taken away, so that a crash or a restart cannot lose what the user had set up."""
        noted = {key: value for key, value in self._noted().items() if key != str(appid)}
        if options:
            noted[str(appid)] = {"title": title, "options": options, "why": why, "instead": instead}
        if self._notes:
            part = self._notes.with_suffix(".part")
            part.write_text(json.dumps(noted, ensure_ascii=False), encoding="utf-8")
            part.replace(self._notes)

    async def give_back(self) -> None:
        """Put back what an interrupted try has left out. Called when the hands arrive."""
        async with self._one:               # not while a try is going on
            for appid, note in self._noted().items():
                if note["why"] == "try":
                    try:
                        await self._put_back(int(appid), note["options"], note.get("instead", ""))
                        log.info("launch options of %s are back after an interrupted try", note["title"])
                    except Refused as no:
                        log.warning("launch options of %s are not back yet: %s", note["title"], no)

    async def launch_options(self, name: str, action: str, remedy: str | None = None) -> dict:
        """Start a game once without its launch options and see whether it runs, remove them for good, or put removed ones back.
        With a remedy they are replaced by launch options of ours instead of removed."""
        instead = INSTEAD.get(remedy or "", "")
        if action not in ("try_without", "remove", "put_back"):
            raise Refused("unknown action")
        async with self._one:
            appid, title = find_game(str(name), await asyncio.to_thread(self._library))
            if appid >= 1 << 31:
                raise Refused(f"{title} was added to Steam by the user; its launch options belong to the program itself and are not touched")
            if action == "try_without" and appid in await asyncio.to_thread(self._running):
                raise Refused(f"first close {title}, which still runs: call stop_game now, then this again")
            options = (await self.hands.do("launch_options", appid=appid))["options"]
            if not instead and "lsfg" in options.lower() and action != "put_back":
                remedy, instead = "disable_lsfg", INSTEAD["disable_lsfg"]
            if action == "put_back":
                if options.strip() and options != self._noted().get(str(appid), {}).get("instead"):
                    raise Refused(f"{title} has launch options already: {harmless(options)}")
                if done := await self._undo_options(appid):
                    return done
                raise Refused(f"no launch options of {title} were removed with this program, so there is nothing to put back")
            if not options.strip() and not instead:
                raise Refused(f"{title} has no launch options, so there is nothing to leave out")
            if options == instead:
                raise Refused(f"{title} is started like that already")
            asked = self._ui()[("ask_try" if action == "try_without" else "ask_keep") + f"_{remedy}" if instead else "ask_try_without" if action == "try_without" else "ask_remove_options"].format(
                game=title, options=options[:60])
            if not await self._confirm(asked):
                raise Refused("the user did not confirm it, nothing was changed")
            self._note(appid, title, options or " ", action if action == "remove" else "try", instead)
            await self.hands.do("launch_options", appid=appid, wanted=instead, expected=options)
            if action == "remove":
                self._undo.append((title, {"appid": appid, "options": options}))
                if instead:
                    return {"done": True, "now": f"{title} is started with {remedy.partition('_')[2]} switched off from now on. Its old launch options are kept and can be put back"}
                return {"done": True, "now": f"{title} has no launch options any more", "removed": harmless(options), "note": "the user can have it undone"}
            try:
                ran = await self._watched_start(appid)
            finally:
                await asyncio.shield(self._put_back(appid, options, instead))
            outcome = {"runs": f"{title} runs without the add-on, so the add-on was the reason. They can have it left out for good (the same call with remove), or repair the add-on",
                       "ended": f"{title} ended at once without the add-on as well, so the add-on is not the only reason",
                       "hangs": f"{title} started without the add-on, but hangs again, so the add-on is not the only reason. Offer to close it (stop_game)",
                       "unknown": f"it was not seen whether {title} runs"}[ran]
            return {"done": True, "result": outcome, "note": "the launch options are set again as before"}

    async def _put_back(self, appid: int, options: str, instead: str = "") -> None:
        await self.hands.do("launch_options", appid=appid, wanted=options.strip() and options, expected=instead)
        self._note(appid)

    async def _watched_start(self, appid: int) -> str:
        before, ran = len(await asyncio.to_thread(self._sessions, appid)), "unknown"
        await self.hands.do("start", game_id=game_id(appid))
        for _ in range(TRY_WAIT_S):
            await asyncio.sleep(1)
            started = (await asyncio.to_thread(self._sessions, appid))[before:]
            if started and started[-1][1] is not None:
                return "ended" if started[-1][1] - started[-1][0] < TRY_GOOD_S else "runs"
            if started and time.time() - started[-1][0] >= TRY_GOOD_S:
                does = (await asyncio.to_thread(self._does, appid)).get("state", "")
                if not does.startswith(("does nothing", "works", "cannot")):
                    return "runs"
                if does.startswith("does nothing") and ran == "hangs":          # twice: it does not come back
                    return ran
                ran = "hangs" if does.startswith("does nothing") else "unknown"          # it may still be loading, so look again until the time is up
        return ran

    async def _undo_options(self, only: int | None = None) -> dict | None:
        """The last removed launch options, or those of one game, also after a restart of the brain."""
        for appid, note in reversed(self._noted().items()):
            if note["why"] == "remove" and only in (None, int(appid)):
                if not await self._confirm(self._ui()["ask_options_back"].format(game=note["title"], options=note["options"][:60])):
                    raise Refused("the user did not confirm it, nothing was changed")
                await self._put_back(int(appid), note["options"], note.get("instead", ""))
                self._undo = [entry for entry in self._undo if entry[1].get("appid") != int(appid)]
                return {"done": True, "now": f"{note['title']} has its launch options again: {harmless(note['options'])}"}
        return None

    async def undo(self) -> dict:
        async with self._one:
            if (not self._undo or "appid" in self._undo[-1][1]) and (done := await self._undo_options()):
                return done
            if not self._undo:
                raise Refused("there is nothing to undo")
            now, (game, before) = await self._playing(), self._undo[-1]
            if now["game"] != game:
                raise Refused(f"the last change was for {game}, which is not running now")
            asked = question(now, before, self._ui(), game)
            done = await self._carry_out(asked, before, game) if asked else {"done": True, "now": summary(now)}
            if done["done"]:
                self._undo.pop()
            return done

    async def start(self, name: str) -> dict:
        async with self._one:
            appid, title = find_game(str(name), await asyncio.to_thread(self._library))
            running = (await self.hands.do("read"))["game"]
            if running and plain(running) == plain(title):
                return {"done": True, "note": f"{title} is already running. If the user wants to close it, call stop_game"}
            ui = self._ui()
            asked = ui["ask_start_too"].format(game=title, running=running) if running else ui["ask_start"].format(game=title)
            if not await self._confirm(asked):
                raise Refused("the user did not confirm it, nothing was started")
            await self.hands.do("start", game_id=game_id(appid))
            for _ in range(START_WAIT_S):
                await asyncio.sleep(1)
                if plain((await self.hands.do("read"))["game"] or "") == plain(title):
                    return {"done": True, "now": f"{title} is running"}
            return {"done": True, "now": f"Steam was told to start {title}; it is not visible yet, which can take a while"}

    async def stop(self) -> dict:
        """Close the running game the way Steam's own menu does. What was not saved is lost, so the question says that. By force only if that did not help, after a second Yes."""
        async with self._one:
            game, which = (await self.hands.do("read"))["game"], {}
            if not game and (there := await asyncio.to_thread(self._running)):          # one that hangs before its first picture
                appid, game = next(reversed(there.items()))
                which = {"game_id": game_id(appid)}

            there = await asyncio.to_thread(self._running)
            known = [number for number, title in there.items() if plain(title) == plain(game or "")] or (list(there) if len(there) == 1 else [])

            async def still() -> bool:
                """Steam may go on naming a game half a minute after it has gone (seen on SteamOS 3.9), and the processes may outlive the picture: it is closed when one of them says so."""
                steam = bool(which) or (await self.hands.do("read"))["game"] == game
                process = not known or known[0] in await asyncio.to_thread(self._running)
                trace.note("closing", steam=steam, process=process if known else None)
                return steam and process
            if not game:
                raise Refused("no game is running")
            if not await self._confirm(self._ui()["ask_stop"].format(game=game)):
                raise Refused("the user did not confirm it, the game keeps running")
            for force in (False, True):
                if force:
                    said = asyncio.create_task(self._confirm(self._ui()["ask_stop_hard"].format(game=game)))
                    try:
                        while not said.done():          # it may close by itself while the question stands there: then nobody has to answer
                            await asyncio.wait([said], timeout=1)
                            if not said.done() and not await still():
                                return {"done": True, "now": f"{game} was closed, it only took a while"}
                    finally:
                        said.cancel()
                    if not said.result():
                        if await still():
                            break
                        return {"done": True, "now": f"{game} was closed, it only took a while"}
                log.info("closing the game%s", " by force" if force else "")
                await self.hands.do("stop", game=game, **which, **({"force": True} if force else {}))          # only this one, even if another has come to the front meanwhile
                for _ in range(STOP_WAIT_S):
                    if not await still():
                        return {"done": True, "now": f"{game} was closed" + (" by force" if force else "")}
                    await asyncio.sleep(1)
            return {"done": False, "reason": f"Steam was told to close {game}, but it is still running. It may need a moment or ask something itself"}

    async def show(self, topic: str, game: str | None = None) -> dict:
        """Where something is on the Deck, in Steam's own words. The question already is the answer; Yes opens the page."""
        entry = GUIDE.get(topic)
        if not entry:
            raise Refused("the guide does not know this. Say that you are not sure where it is; do not guess")
        where, page = " > ".join(entry[self._language()]), entry.get("open")
        if page and "{appid}" in page:
            if not game:
                raise Refused("this is a place of one game; say which one")
            appid, title = find_game(str(game), await asyncio.to_thread(self._library))
            if topic == "game_check_files" and appid >= 1 << 31:
                raise Refused(f"{title} was added to Steam by the user, so Steam has no files of it to check")
            where, page = f"{title} > {where}", page.format(appid=appid)
        if not page or isinstance(self.hands, NoHands):
            self._pin(where)
            return {"done": True, "where": where, "opened": False}
        async with self._one:
            if not await self._confirm(self._ui()["ask_open"].format(where=where)):
                self._pin(where)
                return {"done": True, "where": where, "opened": False, "note": "the user has read where it is and did not want the page opened"}
            await self.hands.do("open", page=page)
            return {"done": True, "where": where, "opened": True}

    async def decky_plugin(self, name: str | None = None, remedy: str | None = None) -> dict:
        """The installed Decky plugins by name, or the page of one of them. They are only opened, never operated."""
        names = (await self.hands.do("plugins"))["names"]
        name = name or (REMEDIES.get(remedy) if remedy else None)
        if not name:
            return {"done": True, "installed": names, "note": "if one of them fits, call this again with its name to open it. You cannot see or change what is in it"}
        found = {plain(n): n for n in names}
        if not (title := found.get(plain(str(name)))):
            raise Refused(f"no Decky plugin is called {name!r}; installed: {', '.join(names)}")
        if remedy and (there := await asyncio.to_thread(self._running)):          # it takes effect at the next start, and the menu lies over a black picture
            raise Refused(f"first close {next(reversed(there.values()))}, which still runs: call stop_game now, then this again")
        where, steps = f"Decky > {title}", self._ui().get(f"remedy_{remedy}", "") if remedy else ""
        async with self._one:
            if not await self._confirm(self._ui()["ask_open"].format(where=where)):
                self._pin(*(steps, STEPS_STAY_S) if steps else (where,))
                return {"done": True, "where": where, "opened": False, "note": "the user has read where it is and did not want it opened"}
            await self.hands.do("open_plugin", name=title)
            if steps:
                self._pin(steps, STEPS_STAY_S)
                return {"done": True, "where": where, "opened": True, "note": "the page is open and the bubble shows every step. Say in one sentence what to switch on: Disable vkBasalt, in the plugin LSFG-VK"}
            return {"done": True, "where": where, "opened": True, "note": "the page is open; the user has to do the rest there"}

    async def adjust(self, **wishes) -> dict:
        """The companion's own looks and voice: no question before it, because nothing of the Deck changes and a word brings the old state back."""
        if not self._adjust:
            raise Refused("not available here")
        try:
            changed = await self._adjust(wishes)
        except ValueError as no:
            raise Refused(str(no)) from None
        return {"done": True, "changed": changed}

    async def _playing(self) -> dict:
        state = await self.hands.do("read")
        if not state.get("game"):
            raise Refused("no game is running; performance settings are only changed for a game")
        return state

    async def _carry_out(self, asked: str, wanted: dict, game: str) -> dict:
        if not await self._confirm(asked):
            raise Refused("the user did not confirm it, nothing was changed")
        now = await self.hands.do("read")
        if now["game"] != game:             # the user left the game while thinking about it
            raise Refused(f"{game} is no longer running, nothing was changed")
        now = await self.hands.do("apply", **wanted)
        reached = all(now[key] == wanted[key] for key in ("unlimited", "tdp_on")) and (now["unlimited"] or now["frame_rate"] == wanted["frame_rate"]) \
            and (not now["tdp_on"] or now["tdp"] == wanted["tdp"])
        if not reached:
            return {"done": False, "reason": "Steam did not take the setting over, perhaps another plugin controls it", "now": summary(now)}
        return {"done": True, "now": summary(now)}


class Hub:
    """A local socket where the tool server and the Decky plugin reach the brain. One JSON object per line.

    The first line says who it is: {"role": "tool", …request…} gets one answer; {"role": "hands"} stays and is given work as
    {"id", "do", …}, answered with {"id", "result"} or {"id", "error"}. Only the same user can open the socket.
    """

    def __init__(self, path: Path, mate: Mate, idle=None) -> None:
        self._path, self._mate, self._idle = path, mate, idle or NoHands()
        self._server = None

    async def __aenter__(self) -> "Hub":
        self._path.unlink(missing_ok=True)
        self._server = await asyncio.start_unix_server(self._visitor, self._path)
        self._path.chmod(0o600)
        self._mate.hands = self._idle
        return self

    async def __aexit__(self, *_) -> None:
        self._server.close()
        self._path.unlink(missing_ok=True)

    async def _visitor(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            first = json.loads(await asyncio.wait_for(reader.readline(), 5))
            if first.pop("role", None) == "hands":
                await RemoteHands(reader, writer).serve(self._mate, self._idle)
            else:
                writer.write(json.dumps(await self._mate.answer(first), ensure_ascii=False).encode() + b"\n")
                await writer.drain()
        except (OSError, ValueError, AttributeError, TimeoutError) as exc:
            log.info("visitor left: %r", exc)
        finally:
            writer.close()


class RemoteHands:
    """The Decky plugin at the other end of the socket. The newest one counts."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader, self._writer = reader, writer
        self._next, self._open = 0, {}

    async def serve(self, mate: Mate, idle) -> None:
        mate.hands = self
        log.info("the Decky plugin is connected")
        back = asyncio.create_task(mate.give_back())
        try:
            while line := await self._reader.readline():
                reply = json.loads(line)
                waiting = self._open.pop(reply.get("id"), None)
                if waiting and not waiting.done():
                    waiting.set_result(reply)
        finally:
            back.cancel()
            for waiting in self._open.values():
                waiting.cancel()
            if mate.hands is self:
                mate.hands = idle

    async def do(self, action: str, **values) -> dict:
        self._next += 1
        number, waiting = self._next, asyncio.get_running_loop().create_future()
        self._open[number] = waiting
        try:
            self._writer.write(json.dumps({**values, "id": number, "do": action}).encode() + b"\n")
            await self._writer.drain()
            reply = await asyncio.wait_for(asyncio.shield(waiting), HANDS_TIMEOUT_S)
        except (OSError, TimeoutError, asyncio.CancelledError) as exc:
            if isinstance(exc, asyncio.CancelledError) and not waiting.cancelled():
                raise
            raise Refused("the Decky plugin did not answer") from None
        finally:
            self._open.pop(number, None)
        if "unknown action" in str(reply.get("error")):
            raise Refused("the installed Decky plugin of Deck-o-Tron is too old for this. The user has to install the current plugin, "
                          "in the Deck-o-Tron menu or from its page on GitHub; nothing was changed")
        if "error" in reply:
            raise Refused(f"Steam refused: {reply['error']}")
        return reply["result"]


def ask_hub(request: dict, timeout: float = 45) -> dict:
    """For the tool server, which is a program of its own: hand a request to the brain. Blocks while the user thinks."""
    import socket
    path = os.environ.get("DECKOTRON_HUB")
    if not path:
        return {"done": False, "reason": "not available here"}
    with suppress(OSError, ValueError), socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect(path)
        s.sendall(json.dumps({"role": "tool", **request}).encode() + b"\n")
        return json.loads(s.makefile().readline())
    return {"done": False, "reason": "no answer"}
