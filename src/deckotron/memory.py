"""What the user has asked the companion to remember: short notes, about themselves or about one game.

Written only on the user's words (see Mate.remember), kept in one file on the Deck. The model gets them with the next question, so they go to
Anthropic like everything that is said. The menu and the command line change the same file while the brain runs, so nothing is held in memory.
"""
import fcntl
import json
import re
import time
from contextlib import contextmanager
from pathlib import Path

LENGTH, MOST = 160, {"user": 30, "game": 30}       # characters of a note; notes about the user, and about each game

# A sentence like this asks for it plainly. Any other one is answered with a question first, because recognition mishears, and because a text on the
# screen or in a log should not change the notes by itself. (One that was read some questions ago can still colour the words of a note that the user asks
# for now; the bubble shows them, and one button takes the note back.) Rather too narrow than too wide: too narrow costs one press.
_PLEASE = r"^\W*((ok|okay|hey|bitte|please|and|und|now|jetzt|also|so)\W+)*"
_NOTE = r"(notiz\w*|zettel\w*|notes?|code\w*|gemerkte\w*|gedächtnis|memory)\b"
ASKED = {"remember": re.compile(
             r"\b(merk|merke|merkt|merken|notier|notiere|notiert) (dir|ihr|die|euch|mal|bitte)\b|\bdir\b.*\b(merken|notieren|aufschreiben)\b|\bvergiss (das |es |bitte )?nicht\b|"
             r"\bdenk (dran|daran)\b|\bschreib\w* (dir|(das|den|die|es) .*auf|.*auf den zettel)|\b(don'?t|do not) forget\b|\b(can|could) you (remember|note) (that|this)\b|"
             + _PLEASE + r"(merk|merke|notier|notiere|remember|note|memori[sz]e|behalt|behalte|halt .* fest|halte .* fest|(write|jot) .*down|(speicher|speichere|save|store|keep) .*"
             + _NOTE + ")", re.I),
         "forget": re.compile(r"\b(vergiss|vergesst)\b(?!( das| es| bitte)? nicht)|" + _PLEASE + r"forget\b|\b(lösch|lösche|streich|streiche|delete|remove|erase)\b.*\b" + _NOTE, re.I)}


# Notes are plain text and go to the brain with every question. A password from a game is what notes are for; one of an account is not.
_ACCOUNT = re.compile(r"bank|konto|kredit|girokarte|ec-?karte|paypal|\bsteam|google|\bapple|amazon|e-?mail|wlan|wi-?fi|\b(credit|debit) card|\baccount", re.I)
_SECRET = re.compile(r"passw[oö]rt|password|geheimzahl|\b(pin|tan)\b", re.I)


def is_secret(text: str) -> bool:
    return bool(_ACCOUNT.search(text) and _SECRET.search(text))


# Words that say nothing about what a note is about.
_EMPTY = set("""der die das den dem des ein eine einen einem einer und oder aber auch nicht kein keine ist sind war hat haben wird muss kann soll bei mit auf für von vom zum zur aus nach vor über unter
 doch jetzt nur noch mal dann hier dort statt anstatt sondern nein ich mir mich mein meine dir dich dein deine merk merke merkt ihr notier notiere notiert schreib schreibe man sich als wie was alt neu
 the and but not are was has have had will must can should with for from its now only then here there instead remember note write down that this than you your one new old""".split())


def same_subject(old: str, new: str) -> bool:
    """Whether a note may take the place of another: they share a word that means something. Recognition once made "Statt Escape Simulator 2" of "Starte …", and that would have replaced a code
    (2027-01-01). A new text that is only a value ("4712") has no subject of its own and may."""
    def words(text: str) -> set[str]:
        return {word for word in re.findall(r"[^\W\d_]{3,}", text.casefold()) if word not in _EMPTY}
    before, after = words(old), words(new)
    return not after or any(a == b or min(len(a), len(b)) >= 4 and (a in b or b in a) for a in before for b in after)


class Full(ValueError):
    pass


def tidy(text: str) -> str:
    return " ".join(str(text).split()).strip("\"„“”'")


class Memory:
    def __init__(self, file: Path) -> None:
        self._file = file

    def notes(self) -> list[dict]:
        """{"id", "text", "game" (None: about the user), "at"}, the oldest first. A broken file is an empty one, and is kept beside it."""
        try:
            notes = json.loads(self._file.read_text(encoding="utf-8"))
            return [n for n in notes if isinstance(n["id"], int) and isinstance(n["text"], str)]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, KeyError):
            broken = self._file.with_suffix(".broken")
            if self._file.exists() and not broken.exists():
                self._file.replace(broken)
            return []

    def add(self, text: str, game: str | None = None, instead_of: list[int] = ()) -> dict:
        """The new note. One with the same words is not kept twice. Raises ValueError if it cannot be kept."""
        text = tidy(text)
        if not text or len(text) > LENGTH:
            raise ValueError(f"a note needs 1 to {LENGTH} characters")
        with self._changing() as notes:
            notes[:] = [n for n in notes if n["id"] not in instead_of and (n["game"], n["text"].casefold()) != (game, text.casefold())]
            if sum(n["game"] == game for n in notes) >= MOST["game" if game else "user"]:
                raise Full("there is no room for another note here")
            self._last = max([n["id"] for n in notes] + [getattr(self, "_last", 0), *instead_of]) + 1
            notes.append({"id": self._last, "text": text, "game": game, "at": time.strftime("%Y-%m-%d %H:%M")})
            return notes[-1]

    def forget(self, ids: list[int] | None = None) -> list[dict]:
        """Remove these notes, or all of them; returns what was removed."""
        with self._changing() as notes:
            gone = [n for n in notes if ids is None or n["id"] in ids]
            notes[:] = [n for n in notes if n not in gone]
            return gone

    def put_back(self, notes: list[dict], without: list[int] = ()) -> None:
        """Undo: these come back, those go."""
        with self._changing() as now:
            known = {n["id"] for n in now}
            now[:] = sorted([n for n in now if n["id"] not in without] + [n for n in notes if n["id"] not in known], key=lambda n: n["id"])

    def for_the_model(self, game: str | None, words: dict) -> str:
        """The notes that matter now: about the user, and of the running game; of every game if none is running."""
        lines = [f"#{n['id']} {n['game'] or words['user']}: {n['text']} ({n['at']})" for n in self.notes() if game is None or n["game"] in (None, game)]
        return "\n".join([words["intro"], *([words["playing"].format(game=game)] if game else []), *(lines or [words["none"]])])

    @contextmanager
    def _changing(self):
        self._file.parent.mkdir(parents=True, exist_ok=True)
        with self._file.with_suffix(".lock").open("w") as lock:         # the menu may write at the same moment
            fcntl.flock(lock, fcntl.LOCK_EX)
            notes = self.notes()
            yield notes
            part = self._file.with_suffix(".part")
            part.write_text(json.dumps(notes, ensure_ascii=False, indent=1), encoding="utf-8")
            part.replace(self._file)
