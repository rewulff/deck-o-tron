"""What the user can choose, and the engines behind the choice: language (persona, strings, recognition, voice) and voice effect."""
import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from functools import partial
from pathlib import Path

from .deck.buttons import TALK, answers, split
from .deck.face import COLOURS, POSITIONS
from .effects import EFFECTS

log = logging.getLogger(__name__)

LOCALES = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(Path(__file__).with_name("locales").glob("*.json"))}


@dataclass(frozen=True)
class Choice:
    language: str = "en-US"
    voice: str = "small"
    position: str = "top-right"
    button: str = "L5"
    bubble: str = "10"          # seconds an answer stays readable
    eyes: str = "60"            # seconds the eyes stay after a dialog, "bubble" for as long as the bubble, or "always"
    look: str = "ask"           # at the game, when asked for help: "ask" every time, "yes" at once, or "no"
    color: str = "red"          # of the eyes
    battery: str = "off"        # percent at which it speaks up by itself
    volume: str = "100"         # percent; 100 is the voice as it was made

    @property
    def valid(self) -> bool:
        return all(value in OPTIONS[name] for name, value in asdict(self).items())

    def but(self, name: str, value: str) -> "Choice":
        """The same with one setting changed; itself if there is no such setting or value."""
        return replace(self, **{name: value}) if value in OPTIONS.get(name, ()) else self


OPTIONS = {     # in the order a settings page shows them
    "position": tuple(POSITIONS), "color": tuple(COLOURS), "eyes": ("bubble", "60", "300", "always"), "bubble": ("5", "10", "20", "40"),
    "volume": tuple(str(n) for n in range(20, 201, 20)), "voice": tuple(EFFECTS), "battery": ("off", "10", "15", "20", "30"), "look": ("ask", "yes", "no"),
    "language": tuple(LOCALES), "button": TALK}


def describe(choice: Choice) -> dict:
    """Everything a body or the Decky plugin needs to show itself and the settings in the current language."""
    ui = LOCALES[choice.language]["ui"]
    names = {"language": {key: locale["name"] for key, locale in LOCALES.items()}}
    return {"ui": ui, "locale": choice.language, "settings": asdict(choice), "options": {
        option: [{"id": key, "name": f"{key} %" if option in ("volume", "battery") and key.isdigit() else names.get(option, {}).get(key) or ui.get(f"{option}_{key}", key)} for key in keys]
        for option, keys in OPTIONS.items()}, "sliders": ["volume"]}


def button_names(talk: str, ui: dict) -> dict[str, str]:
    """The talk button and the two answers as one would say them, for our own texts."""
    said = ui.get(f"button_{talk}", talk)
    held = said.rpartition(" + ")[0] + " + " if split(talk)[0] else ""
    yes, no = answers(talk)
    return {"button": said, "yes": held + yes, "no": held + no}


def system_prompt(locale: dict, games: list[str]) -> str:
    """The persona plus the library: with it the model repairs most titles that recognition got wrong."""
    return "\n".join([*locale["persona"], locale["library"].format(games=", ".join(games))])


class Companion:
    """Holds the engines for the current choice. The brain asks for ``session``, ``voice``, ``transcribe`` and ``ui``.

    Side effects: remembers the choice in ``settings_file``.
    """

    def __init__(self, new_session: Callable[[dict], object], transcribe: Callable[[bytes, str], str],
                 start_piper: Callable[[str, float], object], settings_file: Path | None = None) -> None:
        self._new_session, self._transcribe, self._start_piper = new_session, transcribe, start_piper
        self._file = settings_file
        self._changing = asyncio.Lock()
        self.choice, self.session, self.voice = self.stored() or Choice(), None, None

    @property
    def locale(self) -> dict:
        return LOCALES[self.choice.language]

    def transcribe(self, pcm: bytes) -> str:
        return self._transcribe(pcm, self.locale["speech_language"])

    def describe(self) -> dict:
        return describe(self.choice)

    async def start(self) -> None:
        await self._apply(self.choice, new_language=True, new_voice=True)

    async def change(self, choice: Choice) -> None:
        """Switch. A new language starts a new conversation, because the persona is the system prompt."""
        async with self._changing:
            if not choice.valid:
                log.warning("ignored unknown settings %s", choice)
            elif choice != self.choice:
                await self._apply(choice, new_language=choice.language != self.choice.language,
                                  new_voice=(choice.language, choice.voice) != (self.choice.language, self.choice.voice))
                if self._file:
                    with suppress(OSError):
                        save(choice, self._file)

    def keep(self) -> None:
        """Write the current choice back, so that a failed change is not tried again and again."""
        if self._file:
            with suppress(OSError):
                save(self.choice, self._file)

    async def close(self) -> None:
        if self.session:
            await self.session.close()
        if self.voice:
            self.voice.close()

    async def _apply(self, choice: Choice, new_language: bool, new_voice: bool) -> None:
        locale = LOCALES[choice.language]
        from .voices import Robot       # needs numpy, which the menu has to do without before setup
        voice = await asyncio.to_thread(Robot, partial(self._start_piper, locale["piper_voice"]), choice.voice) if new_voice else self.voice
        if new_language:
            session = self._new_session(locale)
            try:
                await session.warm(locale["warm_up"])
            except BaseException:
                await session.close()
                if new_voice:
                    voice.close()
                raise
            old, self.session = self.session, session
            if old:
                await old.close()
        if new_voice and self.voice:
            self.voice.close()
        voice.gain = int(choice.volume) / 100
        self.voice, self.choice = voice, choice

    def stored(self) -> Choice | None:
        """The settings file, which the command line and the Decky plugin may change while we run."""
        return load(self._file) if self._file else None


def load(file: Path) -> Choice | None:
    with suppress(OSError, ValueError, TypeError):     # no file yet, or a broken one
        choice = Choice(**json.loads(file.read_text()))
        return choice if choice.valid else None
    return None


def save(choice: Choice, file: Path) -> None:
    part = file.with_suffix(".part")
    part.write_text(json.dumps(asdict(choice)))
    part.replace(file)
