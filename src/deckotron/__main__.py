"""Deck-o-Tron: talk to two eyes in the browser."""
import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from pathlib import Path

from .claude_session import MODEL
from .setup import EARS, PIPER, as_json, everything, missing, printed, setup

RUNTIME, LIMITS, NOTES = Path("runtime"), "limits.json", "notes.json"


async def run(args) -> None:
    from . import small, trace, which_brain, workshop
    from .account import note_limits
    from .brain import Brain, listen
    from .claude_session import BrainError, ClaudeSession
    from .claude_api import ClaudeApiSession
    from .companion import Choice, Companion, load, system_prompt
    from .deck_tools import deck_status
    from .deck import hang, status
    from .deck.look import Screen
    from .deck.trouble import sessions
    from .ears import Ears
    from .harness import HarnessSession
    from .mate import Hub, Mate, NoScreen, PretendHands
    from .memory import Memory
    from .voices import Piper

    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)     # end tidily when stopped
    games = deck_status()["installed_games"]
    hub = (args.runtime / "hub.sock").resolve()
    ears = await asyncio.to_thread(Ears, args.ears or args.runtime / "models" / EARS, games)
    memory, screen = Memory(args.runtime / NOTES), Screen() if status.is_deck() else NoScreen()
    which = which_brain.load(args.runtime)
    trace.start(args.runtime, on=(load(args.runtime / "settings.json") or Choice()).trace == "on")
    logging.getLogger().addHandler(trace.Warnings())
    workshop.start(args.runtime, trace.is_on)
    trace.note("start", version=version(), brain=which.kind, place=which.place, model=which.model or args.model, small=which.is_small, python=sys.version.split()[0], system=status.system() if status.is_deck() else sys.platform, games=len(games))

    def think(locale: dict):
        """A new conversation with the chosen brain."""
        more = {"earlier": locale["earlier"], "reminder": locale["reminder"], "hub": str(hub), "notes": lambda: memory.for_the_model(screen.game(), locale["notes"])}
        if which.kind == "claude":
            return ClaudeSession(system_prompt(locale, games), model=args.model, on_limits=partial(note_limits, args.runtime / LIMITS), **more)
        little = which.is_small            # then it chooses first and talks afterwards, with short instructions
        if which.kind == "anthropic":
            return ClaudeApiSession(system_prompt(locale, games), address=which.address, model=which.model, key_file=which_brain.key_file(args.runtime, which.address),
                                    unknown=locale["ui"]["unknown"], unchanged=locale["ui"]["notes_unchanged"], **more)
        return HarnessSession(system_prompt(locale, games, small=little), decide_first=little, games=games if little else (), settings=small.settings(which.model, little), address=which.address, model=which.model, key_file=which_brain.key_file(args.runtime, which.address),
                              unknown=locale["ui"]["unknown"], unchanged=locale["ui"]["notes_unchanged"], **more)
    companion = Companion(think, ears.transcribe, lambda name, speed: Piper(args.runtime / "voices" / f"{name}.onnx", args.runtime / PIPER, speed),
                          args.runtime / "settings.json", which.place)
    try:
        await companion.start()
        brain = Brain(companion, args.runtime / "usage.json")
        mate = Mate(brain.confirm, lambda: companion.locale["ui"],
                    language=lambda: companion.choice.language, pin=brain.pin, tour=brain.start_tour,
                    screen=screen, memory=memory, heard=lambda: brain.question, has_read=brain.has_read, offer=brain.offer, adjust=brain.adjust, may_look=lambda: companion.choice.look, looking=brain.looking,
                    sessions=partial(sessions, Path.home()), running=lambda: hang.running(status.library(Path.home())), does=hang.watch, notes=args.runtime / "launch_options.json",
                    library=lambda: status.library(Path.home()) if status.is_deck() else dict(enumerate(games, 10)))
        async with Hub(hub, mate, None if status.is_deck() else PretendHands()), listen(brain, args.port):
            welcomed = args.runtime / "welcomed"
            brain.first_time = not (welcomed.exists() or (args.runtime / "usage.json").exists())
            welcomed.touch()
            print(f"Deck-o-Tron is awake: http://localhost:{args.port}  (Ctrl+C ends it)", flush=True)
            await asyncio.gather(brain.watch_settings(), brain.watch_battery(partial(status.battery, Path("/"))))
    except BrainError as exc:
        sys.exit(f"the brain does not work: {exc}")
    finally:
        await companion.close()


def version() -> str:
    """Of the program that the plugin has unpacked; a copy for development has none."""
    file = Path(__file__).resolve().parents[2] / "VERSION"
    return file.read_text().strip() if file.is_file() else "development"


def change_settings(runtime: Path, changes: list[str]) -> int:
    """``name=value`` pairs; a running brain picks them up within a second. Without any: show what there is."""
    from .companion import OPTIONS, Choice, load, save
    file = runtime / "settings.json"
    choice = load(file) or Choice()
    for change in changes:
        name, _, value = change.partition("=")
        if value not in OPTIONS.get(name, ()):
            print(f"{change!r} is not possible. Possible are:", file=sys.stderr)
            for option, allowed in OPTIONS.items():
                print(f"  {option}={'|'.join(allowed)}", file=sys.stderr)
            return 2
        choice = choice.but(name, value)
    if changes:
        runtime.mkdir(parents=True, exist_ok=True)
        save(choice, file)
    for name, value in asdict(choice).items():
        print(f"{name}={value}" + ("" if changes else f"    ({', '.join(OPTIONS[name])})"))
    return 0


def show(runtime: Path) -> int:
    """Settings, choices and strings as JSON, for the Decky plugin."""
    from .companion import Choice, describe, load
    from . import which_brain
    print(json.dumps(describe(load(runtime / "settings.json") or Choice(), which_brain.load(runtime).place), ensure_ascii=False))
    return 0


@contextmanager
def _key(runtime: Path, address: str, key: str | None):
    """A file with the key that was typed, or the one that is kept, or None."""
    from .which_brain import key_file
    if key is None:
        yield key_file(runtime, address)
        return
    runtime.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime) as folder:        # only its owner can look into it
        file = Path(folder) / "key"
        file.write_text(key.strip())
        yield file if key.strip() else None


def choose_brain(runtime: Path, changes: list[str]) -> int:
    """Without changes: which brain thinks, as JSON, never the key. "try" lists the models of what comes in as JSON, "use" keeps it. Both read one
    line from stdin: {"kind", "address", "model", "small" (null: its name tells), "key" (null: the one that is kept)}, so that a key is never part of a command line."""
    from . import small
    from . import which_brain as w
    now = w.load(runtime)
    if not changes:
        last = w.last(runtime)
        print(json.dumps(asdict(now) | {"place": now.place, "last": asdict(last) | {"has_key": w.key_file(runtime, last.address) is not None},
                          "sizes": {"pattern": small.SIZE, "largest": small.LARGEST}}))         # with these the menu reads a name as we do
        return 0
    try:
        wish = json.loads(sys.stdin.readline())
        which, key = w.tidy(str(wish.get("kind")), str(wish.get("address") or ""), str(wish.get("model") or ""), wish.get("small")), wish.get("key")
        if changes == ["use"]:
            if which.kind != "claude" and not which.model:
                raise ValueError("brain_no_model")
            if which.kind in w.SUGGESTED:           # a wrong key is told now, not with the first question
                with _key(runtime, which.address, key) as file:
                    w.models(which, file)
            w.save(runtime, which, key)
            print("{}")
            return 0
        with _key(runtime, which.address, key) as file:
            print(json.dumps({"models": w.models(which, file)}))
        return 0
    except ValueError as no:
        why = str(no)
        if why == "brain_no_list" and changes == ["try"] and (names := w.known(runtime, which.address)):
            print(json.dumps({"models": names, "known": True}))
            return 0
        print(json.dumps({"problem": why if why.startswith("brain_") else "brain_no_list"}))
        return 0


def ask_workshop(runtime: Path, changes: list[str]) -> int:
    """The computer of the developer mode, as JSON, never its code. "connect" reads address and code from stdin, an empty line ends the connection; "latest" asks what it offers."""
    from . import workshop
    told = {}
    try:
        if changes == ["connect"]:
            workshop.connect(runtime, sys.stdin.readline())
        kept = workshop.stored(runtime)
        told = {"address": kept.get("address", "").removeprefix("http://"), "device": kept.get("device", "")}
        if changes == ["latest"] and kept:
            told["new"] = workshop.latest(kept)
    except ValueError as no:
        told["problem"] = str(no) if str(no).startswith("workshop_") else "workshop_bad_address"
    print(json.dumps(told))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="deck-o-tron", description=__doc__,
        epilog="Side effects: 'setup' downloads about 910 MB into the runtime folder: speech models, voices and the speech program Piper, "
               "which has its own licence (GPL-3.0). 'run' listens on 127.0.0.1, starts one "
               "isolated claude process that uses the logged-in subscription, or asks the address chosen with 'brain', and counts the tokens in runtime/usage.json. "
               "'install-claude' runs Anthropic's official installer for Claude Code, unchanged, in the home directory. "
               "'logout' signs Claude Code out on this device, for every program that uses it here. "
               "'notes' shows what it was asked to remember, 'forget' removes some of it from runtime/notes.json for good. "
               "'phone-key' opens a page in the home network for five minutes, to enter a key with the phone. "
               "'workshop' shows which computer in the home network gets the record of the developer mode and offers new versions, 'workshop connect' reads its address and code. "
               "'trace' shows what the developer mode has recorded, 'set trace=on' switches it on. "
               "'tour' lets the running brain show what it can do. "
               "'set' changes runtime/settings.json, as the side panel does; a running brain follows it. "
               "No Steam Deck is contacted.")
    parser.add_argument("action", nargs="?", choices=("run", "setup", "set", "describe", "account", "login", "logout", "tour", "install-claude", "notes", "forget", "brain", "trace", "phone-key", "workshop"), default="run")
    parser.add_argument("changes", nargs="*", metavar="name=value", help="for 'set': language, color, position, button; alone it shows the choices. For 'forget': numbers of notes, or 'all'. For 'trace': how many of the last questions")
    parser.add_argument("--json", action="store_true", help="for 'setup': progress as JSON lines, for the Decky plugin")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--model", default=MODEL, help=f"claude model, by name or alias (default: {MODEL}; if it is gone, the CLI takes another)")
    parser.add_argument("--ears", type=Path, metavar="GGUF", help=f"another transcribe.cpp speech model (default: {EARS} in the runtime folder)")
    parser.add_argument("--runtime", type=Path, default=RUNTIME, help="models and usage counter (default: ./runtime)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    if args.action == "setup":
        sys.exit(setup(args.runtime, everything(), as_json if args.json else printed))
    if args.action == "set":
        sys.exit(change_settings(args.runtime, args.changes))
    if args.action == "workshop":
        sys.exit(ask_workshop(args.runtime, args.changes))
    if args.action == "phone-key":
        from .companion import LOCALES, Choice, load
        from .phone_key import receive
        language = (load(args.runtime / "settings.json") or Choice()).language
        sys.exit(receive(args.changes[0] if args.changes else "own", LOCALES[language]["ui"], language))
    if args.action == "brain":
        sys.exit(choose_brain(args.runtime, args.changes))
    if args.action in ("notes", "forget"):
        from .memory import Memory
        memory = Memory(args.runtime / NOTES)
        if args.action == "forget":
            if args.changes != ["all"] and not (args.changes and all(c.isdigit() for c in args.changes)):
                parser.error("'forget' takes the numbers of notes, or 'all'")
            memory.forget(None if args.changes == ["all"] else [int(c) for c in args.changes])
        print(json.dumps(memory.notes(), ensure_ascii=False))
        return
    if args.action == "trace":
        from .trace import readable
        print(readable(args.runtime, int(args.changes[0]) if args.changes and args.changes[0].isdigit() else 10))
        return
    if args.action == "describe":
        sys.exit(show(args.runtime))
    if args.action == "install-claude":
        from . import account
        sys.exit(asyncio.run(account.install()))
    if args.action == "tour":
        from .mate import ask_hub
        os.environ["DECKOTRON_HUB"] = str((args.runtime / "hub.sock").resolve())
        told = ask_hub({"do": "start_tour"}, 15)
        sys.exit(0 if told["done"] else f"no tour: {told['reason']}")
    if args.action in ("account", "login", "logout"):
        from . import account
        if args.action != "account":
            failed = asyncio.run(account.login() if args.action == "login" else account.logout())
            if not failed:
                (args.runtime / LIMITS).unlink(missing_ok=True)         # they were the previous account's
            sys.exit(failed)
        print(json.dumps(asyncio.run(account.account()) | {"limits": account.noted_limits(args.runtime / LIMITS)}))
        return
    if args.changes:
        parser.error("only 'set' takes name=value")
    if lacking := missing(args.runtime, [d for d in everything() if not (args.ears and d.target.endswith(EARS))]):
        sys.exit("missing: " + ", ".join(d.target for d in lacking) + "\nrun: deck-o-tron setup")
    try:
        asyncio.run(run(args))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass


if __name__ == "__main__":
    main()
