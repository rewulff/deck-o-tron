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

# A sentence with one of these asks for it plainly. Without one the user is asked first, because recognition mishears, and because a text on the
# screen or in a log must never change the notes by itself.
ASKED = {"remember": re.compile(r"\b(\w*merk\w*|notier\w*|noti[zt]\w*|schreib\w*|speicher\w*|behalt\w*|zettel\w*|denk (dran|daran)|halt\w* .*fest|vergiss (\w+ )?nicht|"
                                r"nicht vergessen|remember\w*|notes?|memori[sz]e|write|jot|save|store|keep|don'?t forget|do not forget)\b", re.I),
         "forget": re.compile(r"\b(vergiss\w*|vergess\w*|lösch\w*|streich\w*|entfern\w*|weg damit|stimmt nicht|falsch\w*|\w*merk\w*|notier\w*|"
                              r"forget\w*|delete|remove|erase|wrong|remember\w*|notes?)\b", re.I)}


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
