"""The developer mode: a detailed record of every question, to find out afterwards why an answer was as it was. Off unless the user switches it on.

Side effects, only while it is on: writes what was heard, what went to the model and came back, what the tools said, waiting times and errors into
``<runtime>/trace/<day>.jsonl``, which only the user of the Deck can read. Never sound, pictures or keys. Files are deleted after a
week: when the program starts, with the first line of a day, and by the plugin if the program is off. A day that has become too long is not continued. If the user has connected a computer, ``workshop.py`` sends it there.
"""
import json
import logging
import os
import re
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

DAYS, LONGEST, CUT = 7, 20_000_000, 8000
_KEY = re.compile(r"\b(sk-[\w-]{8,}|Bearer\s+\S+)")
_folder: Path | None = None
_on, _day = False, ""


def tidy(folder: Path) -> None:
    for file in folder.glob("*.jsonl"):
        with suppress(OSError):
            if time.time() - file.stat().st_mtime > DAYS * 86400:
                file.unlink()


def start(runtime: Path, on: bool) -> None:
    global _folder
    _folder = runtime / "trace"
    tidy(_folder)
    switch(on)


def switch(on: bool) -> None:
    global _on
    _on = on and _folder is not None


def is_on() -> bool:
    return _on


def _short(value):
    if isinstance(value, str):
        value = _KEY.sub("<key>", value)
        return "<picture>" if value.startswith("data:image") else value if len(value) <= CUT else value[:CUT] + f" … ({len(value)} characters)"
    if isinstance(value, dict):
        return {str(name): _short(v) for name, v in value.items()}
    return [_short(v) for v in value] if isinstance(value, (list, tuple)) else value


def note(what: str, **values) -> None:
    """One line of the record. Never in the way: what cannot be written is lost."""
    global _day
    if not _on:
        return
    with suppress(OSError, TypeError, ValueError):
        _folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        now = datetime.now()
        if _day != (_day := f"{now:%Y-%m-%d}"):         # a Deck that only sleeps may run for weeks
            tidy(_folder)
        file = _folder / f"{now:%Y-%m-%d}.jsonl"
        with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as out:
            if out.tell() < LONGEST:
                out.write(json.dumps({"at": now.isoformat(timespec="milliseconds"), "what": what} | _short(values), ensure_ascii=False, default=str) + "\n")


class Warnings(logging.Handler):
    """Warnings and errors of the whole program belong to the record."""

    def emit(self, record: logging.LogRecord) -> None:
        if _on and record.levelno >= logging.WARNING:
            note("log", level=record.levelname, where=record.name, text=self.format(record))


def readable(runtime: Path, last: int = 10) -> str:
    """The last questions as text, for whoever looks into it."""
    entries = []
    for file in sorted((runtime / "trace").glob("*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            with suppress(ValueError):
                entries.append(json.loads(line))
    heard = [i for i, entry in enumerate(entries) if entry["what"] == "heard"]
    begin = heard[-last] if len(heard) >= last else 0
    out = []
    for entry in entries[begin:]:
        at, what = entry.pop("at").replace("T", " ")[5:23], entry.pop("what")
        if what == "heard":
            out.append("")
        out.append(f"{at}  {what:12}" + "  ".join(f"{name}={value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}" for name, value in entry.items()))
    return "\n".join(out).strip() or "nothing recorded: switch the developer mode on in the menu, or with: deck-o-tron set trace=on"
