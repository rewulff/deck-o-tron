"""Turn the model's tagged token stream into things to say and things to show.

Contract: ``<say>…</say><show>…</show><mood>…</mood>``. The parser is tolerant: tags may be split
anywhere, left open or missing. Text outside the tags is dropped; an answer without any tag is
shown (two sentences) and never spoken.
"""
import re
from dataclasses import dataclass

MOODS = ("neutral", "amused", "doubtful", "alarmed", "smug", "annoyed", "kind", "delighted", "crying")


@dataclass(frozen=True)
class Say:
    """One complete sentence for the ear."""
    text: str


@dataclass(frozen=True)
class Show:
    """The whole bubble text so far; replaces the previous one."""
    text: str


@dataclass(frozen=True)
class Mood:
    mood: str


Event = Say | Show | Mood

_TAG = re.compile(r"<(/?)(say|show|mood)>", re.I)
_TAGS = tuple(f"<{slash}{name}>" for slash in ("", "/") for name in ("say", "show", "mood"))
_END = re.compile(r"[.!?…]+[\"“”»)]*\s+(?=[\"„“»(]?[A-ZÄÖÜ0-9])")
_ABBREVIATION = re.compile(r"\b(?:z|B|u|a|d|ca|bzw|Nr|Dr|St|evtl|ggf|inkl|max|min)\.\s+$")


def _split(text: str) -> list[str]:
    """Split into sentences; the last item is the (possibly unfinished) rest."""
    parts, start = [], 0
    for match in _END.finditer(text):
        if _ABBREVIATION.search(text[start:match.end()]):
            continue
        parts.append(text[start:match.end()].strip())
        start = match.end()
    return parts + [text[start:]]


def two_sentences(text: str) -> str:
    return " ".join(_split(text.strip())[:2]).strip()


class AnswerParser:
    def __init__(self) -> None:
        self.raw = ""
        self._buffer = ""       # may end in half a tag
        self._inside = ""       # name of the open tag, or ""
        self._text = {"say": "", "show": "", "mood": ""}
        self._spoken: list[str] = []
        self._shown = ""
        self._clean = True
        self._closed: set[str] = set()

    @property
    def wellformed(self) -> bool:
        return self._clean and not self._inside and {"say", "show"} <= self._closed

    def feed(self, chunk: str) -> list[Event]:
        self.raw += chunk
        self._buffer += chunk
        out: list[Event] = []
        while match := _TAG.search(self._buffer):
            out += self._take(self._buffer[:match.start()])
            self._buffer = self._buffer[match.end():]
            closing, name = match.group(1), match.group(2).lower()
            if closing:
                self._clean &= name == self._inside
                out += self._close()
            else:
                self._clean &= not self._inside
                out += self._close()
                self._inside, self._text[name] = name, ""
        keep = self._half_tag()
        cut = len(self._buffer) - keep
        out += self._take(self._buffer[:cut])
        self._buffer = self._buffer[cut:]
        return out

    def finish(self) -> list[Event]:
        out = self._take(self._buffer)
        self._buffer = ""
        self._clean &= not self._inside
        out += self._close()
        if not self._shown:
            text = " ".join(self._spoken) if self._closed else self.raw
            out += self._show(text)
        return out

    def _half_tag(self) -> int:
        """Length of the buffer's tail that could still become one of our tags."""
        at = self._buffer.rfind("<")
        tail = self._buffer[at:].lower() if at >= 0 else ""
        return len(tail) if tail and any(tag.startswith(tail) for tag in _TAGS) else 0

    def _take(self, text: str) -> list[Event]:
        if not self._inside or not text:
            return []
        self._text[self._inside] += text
        if self._inside == "say":
            *done, self._text["say"] = _split(self._text["say"])
            return self._say(done)
        return self._show(self._text["show"]) if self._inside == "show" else []

    def _close(self) -> list[Event]:
        name, self._inside = self._inside, ""
        if not name:
            return []
        self._closed.add(name)
        if name == "say":
            return self._say([self._text["say"]])
        if name == "mood":
            mood = self._text["mood"].strip().lower()
            return [Mood(mood if mood in MOODS else "neutral")]
        return []

    def _say(self, sentences: list[str]) -> list[Event]:
        sentences = [s.strip() for s in sentences if s.strip()]
        self._spoken += sentences
        return [Say(s) for s in sentences]

    def _show(self, text: str) -> list[Event]:
        text = two_sentences(text)
        if not text or text == self._shown:
            return []
        self._shown = text
        return [Show(text)]


def _table(units: dict[str, str], hours, clock, comma: str | None) -> list:
    table = [(re.compile(r"[*_`#]+"), ""),
             (re.compile(r"\b(\d+):(\d\d)\s*h\b"), hours),
             *([(re.compile(r"\b(\d+):(\d\d)\s*Uhr\b"), clock)] if clock else []),
             *([(re.compile(r"(\d),(\d)"), rf"\1 {comma} \2")] if comma else []),
             (re.compile(r"(\d)\s*°\s*C?\b"), rf"\1 {units['°']}"),
             (re.compile(r"(\d)\s*%"), rf"\1 {units['%']}")]
    return table + [(re.compile(rf"(\d)\s*{unit}\b", re.I if unit == "fps" else 0), rf"\1 {word}")
                    for unit, word in units.items() if unit.isalpha()]


def _german_hours(m: re.Match) -> str:
    return ("eine Stunde" if int(m[1]) == 1 else f"{int(m[1])} Stunden") + (f" {int(m[2])}" if int(m[2]) else "")


def _english_hours(m: re.Match) -> str:
    return ("one hour" if int(m[1]) == 1 else f"{int(m[1])} hours") + (f" {int(m[2])}" if int(m[2]) else "")


# English names the way the German voice has to read them, chosen by letting our own recogniser write them down. Piper takes [[…]] as phonetic script.
_NAMES = [(re.compile(rf"\b{name}\b", re.I), sound) for name, sound in {
    r"Proton\s?DB": "[[pʁˈoːtɔn deːbˈeː]]", "Valve": "[[vˈɛlf]]", "LSFG(-VK)?": "El-Ess-Eff-Geh", "vkBasalt": "Fau-Kah-Basalt", "Lossless Scaling": "Loss-less Skäjling",
    "Steam": "Stiem"}.items()]

# Units the engines spell out letter by letter. Plain integers are left to the engine.
_EAR = {
    "de": _table({"°": "Grad", "%": "Prozent", "Hz": "Hertz", "GB": "Gigabyte", "W": "Watt", "fps": "Bilder pro Sekunde"},
                 _german_hours, lambda m: f"{int(m[1])} Uhr" + (f" {int(m[2])}" if int(m[2]) else ""), "Komma") + _NAMES,
    "en": _table({"°": "degrees", "%": "percent", "Hz": "hertz", "GB": "gigabytes", "W": "watts", "fps": "frames per second"},
                 _english_hours, None, None),
}


def for_the_ear(text: str, language: str = "de") -> str:
    """Safety net behind the prompt: units and times in words, no markdown."""
    for pattern, replacement in _EAR[language]:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s+", " ", text).strip()
