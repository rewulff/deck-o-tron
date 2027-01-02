"""Decky backend: switches Deck-o-Tron on and off and changes its settings. Standard library only.

Brain and body run as services of their own (see scripts/deck-o-tron), so a restart of Decky does not end a conversation.
Side effects: starts and stops these services and remembers whether they should run in Decky's settings folder for this plugin. "Set up" puts
the program into ~/.local/share/deck-o-tron/app and lets it download about 1 GB there; a second button runs Anthropic's installer for Claude Code.
While the menu is open it asks GitHub for a new version, at most once a day or when the user presses the button. In the developer mode it asks the computer that the user
has connected instead. It installs none itself.
"""
import asyncio
import json
import os
import re
import shutil
import time
import zipfile
from contextlib import suppress
from pathlib import Path

import decky

PROGRAM = Path(decky.DECKY_USER_HOME) / ".local/share/deck-o-tron/app/deck-o-tron"
BUNDLE = Path(decky.DECKY_PLUGIN_DIR) / "dist/app.zip"
HUB = PROGRAM.parent / "runtime/hub.sock"
MEMORY = Path(decky.DECKY_PLUGIN_SETTINGS_DIR) / "on"
REPOSITORY = "rewulff/deck-o-tron"
LATEST = MEMORY.with_name("latest.json")       # what GitHub said last, and when
ASK_AGAIN_S = 24 * 3600


def environment() -> dict[str, str]:
    """Only what our program needs. Decky is a packed Python program and would hand its own libraries down."""
    runtime = f"/run/user/{os.getuid()}"
    return {"HOME": decky.DECKY_USER_HOME, "USER": decky.DECKY_USER, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
            "XDG_RUNTIME_DIR": runtime, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus"}


def bundled(name: str) -> str:
    with zipfile.ZipFile(BUNDLE) as archive:
        return archive.read(name).decode()


def outdated() -> bool:
    """Whether the program in the home directory has to be (re)placed by ours. One without VERSION was put there for development."""
    if not PROGRAM.is_file():
        return True
    version = PROGRAM.with_name("VERSION")
    return version.is_file() and BUNDLE.is_file() and version.read_text() != bundled("VERSION")


def unpack() -> None:
    """Put our program into the home directory. Settings, models and everything else in "runtime" stay."""
    app = PROGRAM.parent
    fresh = app.with_name("app.new")
    shutil.rmtree(fresh, ignore_errors=True)
    with zipfile.ZipFile(BUNDLE) as archive:
        archive.extractall(fresh)
    (fresh / PROGRAM.name).chmod(0o755)
    app.mkdir(parents=True, exist_ok=True)
    (app / "VERSION").unlink(missing_ok=True)
    for item in sorted(fresh.iterdir(), key=lambda item: item.name == "VERSION"):       # VERSION last: only a complete copy counts
        old = app / item.name
        shutil.rmtree(old) if old.is_dir() else old.unlink(missing_ok=True)
        item.rename(old)
    fresh.rmdir()


def number(version: str) -> tuple[int, ...]:
    """1.10.0 is newer than 1.9.0. Anything that is not such a version counts as none."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version)
    return tuple(map(int, found.groups())) if found else ()


def installable(release: dict) -> dict | None:
    """Version, address and checksum of a release, or None unless it is one of ours with everything Decky needs to check it."""
    version = ".".join(map(str, number(str(release.get("tag_name")))))
    name = f"Deck-o-Tron-{version}.zip"
    for asset in release.get("assets", []):
        checksum = re.fullmatch(r"sha256:([0-9a-f]{64})", str(asset.get("digest")))
        if version and asset.get("name") == name and checksum:
            return {"version": version, "sha256": checksum[1],
                    "url": f"https://github.com/{REPOSITORY}/releases/download/{release['tag_name']}/{name}"}
    return None


async def fetch(url: str) -> bytes:
    """With curl, because Decky's packed Python brings no certificates of its own. OSError if it did not work."""
    process = await asyncio.create_subprocess_exec("curl", "-fsS", "--proto", "=https", "--max-time", "15", "--max-filesize", "1000000", url,
                                                   env=environment(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.PIPE)
    out, err = await process.communicate()
    if process.returncode:
        raise OSError(err.decode(errors="replace").strip()[-200:])
    return out


def remember(on: bool) -> None:
    MEMORY.parent.mkdir(parents=True, exist_ok=True)
    MEMORY.write_text("1" if on else "0")


async def ask(*arguments: str, timeout: float = 20, say: str | None = None) -> tuple[bool, str]:
    """Run our program; whether it worked, and what it said. ``say`` goes to its input: for what must not stand in a command line."""
    process = await asyncio.create_subprocess_exec(str(PROGRAM), *arguments, env=environment(), stdin=asyncio.subprocess.DEVNULL if say is None else asyncio.subprocess.PIPE,
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(process.communicate(None if say is None else say.encode()), timeout)
    except TimeoutError:
        process.kill()
        await process.wait()
        return False, f"{arguments[0]} took too long"
    if process.returncode:
        decky.logger.error("%s: %s", " ".join(arguments), err.decode(errors="replace").strip()[-500:])
        return False, err.decode(errors="replace").strip()
    return True, out.decode(errors="replace").strip()


class Plugin:
    _login = None           # the running sign-in and the task that listens to it
    _said = {}              # what it said so far: "links", "problem", "done"
    _setup = None           # the task that fetches everything
    _progress = None        # what it said last, for a menu that is opened meanwhile
    _hub = None             # the task that waits for work from the brain, and its open end
    _writer = None
    _phone = None           # the page for entering a key with the phone, and the task that listens to it
    _phone_key = ""         # what came from there, until it is used or the window is closed
    _phone_said = {}

    async def state(self) -> str:
        """missing, incomplete, off, waking, awake or failed. Cheap enough to ask every second."""
        if not PROGRAM.is_file():
            return "missing"
        worked, said = await ask("state")
        if worked and said == "awake" and not MEMORY.is_file():
            remember(True)          # started without the switch, for example over SSH: bring that back as well
        return said if worked else "failed"

    async def describe(self) -> dict | None:
        """Settings, choices and strings in the chosen language."""
        worked, said = await ask("describe") if PROGRAM.is_file() else (False, "")
        return json.loads(said) if worked else None

    async def texts(self, language: str) -> dict:
        """The strings of the menu before there is a program to ask."""
        with suppress(OSError, KeyError, ValueError):
            return json.loads(bundled(f"src/deckotron/locales/{language}.json"))["ui"]
        return json.loads(bundled("src/deckotron/locales/en-US.json"))["ui"]

    async def setup(self, language: str = "") -> None:
        """Unpack the program and let it fetch the rest. Goes on while the menu is closed; what happens arrives as "setup" events."""
        if not self._setup or self._setup.done():
            self._progress = None
            self._setup = asyncio.create_task(self._set_up(language))

    async def progress(self) -> dict | None:
        """What the running setup said last, or why the last one failed; else None. The menu asks for it, see login_state."""
        running = self._setup and not self._setup.done()
        return self._progress if running or (self._progress or {}).get("event") == "failed" else None

    async def _tell(self, event: dict) -> None:
        self._progress = event
        await decky.emit("setup", event)

    async def _set_up(self, language: str) -> None:
        last = {"event": "failed", "text": "", "reason": "unknown"}
        try:
            if outdated():
                await asyncio.to_thread(unpack)
            if language and not (PROGRAM.parent / "runtime/settings.json").is_file():
                await ask("set", f"language={language}")
            process = await asyncio.create_subprocess_exec(str(PROGRAM), "setup", "--json", env=environment(), stdin=asyncio.subprocess.DEVNULL,
                                                           stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            complaints = asyncio.create_task(process.stderr.read())
            try:
                async for line in process.stdout:
                    last = json.loads(line)
                    if last["event"] != "failed":
                        await self._tell(last)
                await process.wait()
            finally:
                if process.returncode is None:
                    process.kill()
            if process.returncode == 0:
                await self._tell({"event": "done"})
                if MEMORY.is_file() and MEMORY.read_text() == "1":
                    await ask("start")
                return
            if last["event"] != "failed":
                last = {"event": "failed", "text": (await complaints).decode(errors="replace").strip()[-300:], "reason": "unknown"}
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            last = {"event": "failed", "text": str(exc), "reason": "unknown"}
        decky.logger.error("setup: %s", last["text"])
        await self._tell(last)

    async def install_claude(self) -> str:
        """Run Anthropic's own installer, after the user pressed the button for it. An empty string if it worked, else why not."""
        worked, said = await ask("install-claude", timeout=900)
        return "" if worked else said or "failed"

    async def switch(self, on: bool) -> str:
        remember(on)
        await ask("start" if on else "stop")
        return await self.state()

    async def change(self, name: str, value: str) -> dict | None:
        await ask("set", f"{name}={value}")
        return await self.describe()

    async def update(self, now: bool = False) -> dict:
        """{"installed": …, "new": None or {"version", "url", "sha256"}, "reached": …, "from"?: …}. Asks GitHub at most once a day unless ``now``, or in the developer mode
        the computer that the user has connected, every time."""
        installed = json.loads((Path(decky.DECKY_PLUGIN_DIR) / "package.json").read_text())["version"]
        if source := await self._workshop():
            offer = source.get("new")
            return {"installed": installed, "reached": "problem" not in source, "from": source["address"], "new": offer if offer and number(offer["version"]) > number(installed) else None}
        known, reached = {"at": 0, "latest": None}, True
        with suppress(OSError, ValueError):
            known = json.loads(LATEST.read_text())
        if now or not 0 <= time.time() - known["at"] < ASK_AGAIN_S:
            try:
                latest = installable(json.loads(await fetch(f"https://api.github.com/repos/{REPOSITORY}/releases/latest")))
                known = {"at": time.time(), "latest": latest}
            except (OSError, ValueError, AttributeError) as exc:
                decky.logger.error("update: %s", exc)
                known, reached = known | {"at": time.time()}, False         # not again before tomorrow either, unless the button is pressed
            with suppress(OSError):
                LATEST.parent.mkdir(parents=True, exist_ok=True)
                LATEST.write_text(json.dumps(known))
        latest = known["latest"]
        return {"installed": installed, "reached": reached, "new": latest if latest and number(latest["version"]) > number(installed) else None}

    async def _workshop(self) -> dict:
        """What the connected computer offers; {} unless there is one and the developer mode is on."""
        about = await self.describe()
        if not about or about["settings"].get("trace") != "on":
            return {}
        worked, said = await ask("workshop", "latest")
        told = json.loads(said) if worked else {}
        return told if told.get("address") else {}

    async def workshop(self) -> dict:
        """{"address", "device"} of the connected computer, both empty without one."""
        worked, said = await ask("workshop") if PROGRAM.is_file() else (False, "")
        return json.loads(said) if worked else {"address": "", "device": ""}

    async def workshop_connect(self, typed: str) -> dict:
        """Connect with "address:port/code", or end it with "". {"address", "device", "problem"?}"""
        worked, said = await ask("workshop", "connect", say=typed.replace("\n", " ") + "\n")
        return json.loads(said) if worked else {"address": "", "device": "", "problem": "workshop_unreached"}

    async def notes(self) -> list[dict]:
        """What the user has asked it to remember."""
        worked, said = await ask("notes") if PROGRAM.is_file() else (False, "")
        return json.loads(said) if worked else []

    async def forget(self, which: str) -> list[dict]:
        """Delete one note by its number, or "all"; returns what is left."""
        worked, said = await ask("forget", which)
        return json.loads(said) if worked else await self.notes()

    async def tour(self) -> bool:
        """Let the running Deck-o-Tron show what it can do."""
        return (await ask("tour"))[0]

    async def brain(self) -> dict:
        """Which brain thinks: kind, address, model, whether that is a small one, place, the last one that was not Claude Code, and whether there is a key for it; never the key itself."""
        worked, said = await ask("brain") if PROGRAM.is_file() else (False, "")
        return json.loads(said) if worked else {"kind": "claude", "address": "", "model": "", "place": "Anthropic", "last": {"kind": "claude", "address": "", "model": "", "has_key": False}}

    def _with_key(self, wish: dict) -> str:
        """What goes to the program. A key that came from the phone is known here only; the menu says "phone" instead."""
        phone = wish.pop("phone", False)
        return json.dumps(wish | ({"key": self._phone_key} if phone else {})) + "\n"

    async def phone_key_start(self, kind: str) -> None:
        """Open the page for the phone. phone_key_state says how it goes."""
        await self.phone_key_stop()
        process = await asyncio.create_subprocess_exec(str(PROGRAM), "phone-key", kind if kind in ("anthropic", "openai") else "own", env=environment(), stdin=asyncio.subprocess.DEVNULL,
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

        async def follow() -> None:
            while line := await process.stdout.readline():
                event = json.loads(line)
                if event["event"] == "key":
                    self._phone_key = event["key"]
                    self._phone_said = {"got": event["key"][-4:]}
                else:
                    self._phone_said = {name: event[name] for name in ("link", "problem") if name in event}
            if "link" in self._phone_said:
                self._phone_said = {"problem": "phone_ended"}
        self._phone = process, asyncio.create_task(follow())

    async def phone_key_state(self) -> dict:
        """{} | {"link"} | {"got": the last four letters} | {"problem": key of a text}"""
        return self._phone_said

    async def phone_key_stop(self) -> None:
        """Close the page and forget the key: called when the window is closed, too."""
        (process, listener), self._phone = self._phone or (None, None), None
        self._phone_key, self._phone_said = "", {}
        if process:
            listener.cancel()
            if process.returncode is None:
                process.kill()
                await process.wait()

    async def brain_models(self, wish: dict) -> dict:
        """{"models": […]} of what the user has typed, or {"problem": key of a text}."""
        worked, said = await ask("brain", "try", say=self._with_key(wish))
        return json.loads(said) if worked else {"problem": "brain_unreached"}

    async def use_brain(self, wish: dict) -> dict:
        """Keep it, and begin a new conversation if it is awake, or for the first time."""
        worked, said = await ask("brain", "use", say=self._with_key(wish))
        told = json.loads(said) if worked else {"problem": "brain_unreached"}
        if "problem" not in told:
            state = await self.state()
            if state == "off" and not MEMORY.is_file() and wish.get("kind") != "claude":         # nobody has switched it off: a new user expects it to begin now
                await self.switch(True)
            elif state in ("awake", "waking", "failed"):
                await ask("start")
        return told

    async def account(self) -> dict:
        """{"installed": …, "signed_in": …} for the Claude Code CLI."""
        worked, said = await ask("account") if PROGRAM.is_file() else (False, "")
        return json.loads(said) if worked else {"installed": False, "signed_in": False}

    async def logout(self) -> bool:
        """Sign Claude Code out on this Deck, after the user confirmed it, and switch Deck-o-Tron off: it cannot answer any more."""
        await self.login_stop()
        wanted = await self.state() in ("awake", "waking")
        worked, _ = await ask("logout", timeout=40)
        if worked:
            await self.switch(False)
            if wanted:
                MEMORY.unlink(missing_ok=True)      # it was the sign-out that ended it, so the next sign-in brings it back
        return worked

    async def login_start(self) -> None:
        """Sign in with the CLI. The window asks login_state what happens; only the end is an event, for the notification."""
        await self.login_stop()
        self._said = {}
        process = await asyncio.create_subprocess_exec(str(PROGRAM), "login", env=environment(), stdin=asyncio.subprocess.PIPE,
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        self._login = process, asyncio.create_task(self._follow(process))

    async def login_state(self) -> dict:
        """{"running": …} and what was said so far. Asked for, not sent: Decky keeps showing the page of the previous version after an update,
        and that page gets no events any more. Decky also writes every event into its log, where the links do not belong."""
        return self._said | {"running": bool(self._login and not self._login[1].done())}

    async def login_code(self, code: str) -> None:
        """Hand a typed code on to the CLI. It is not kept and never logged."""
        self._said.pop("problem", None)
        if self._login:
            with suppress(ConnectionError):
                self._login[0].stdin.write("".join(code.split()).encode() + b"\n")
                await self._login[0].stdin.drain()

    async def login_stop(self) -> None:
        if self._login:
            (process, listener), self._login = self._login, None
            self._said.pop("links", None)
            listener.cancel()
            process.stdin.close()               # our program ends the CLI when nobody listens any more
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()

    async def _follow(self, process) -> None:
        while line := await process.stdout.readline():
            event = json.loads(line)
            self._said[event["event"]] = event
            if event["event"] != "done":
                continue
            self._said.pop("links", None)
            signed_in = event["ok"]
            state = await self.state() if signed_in else ""
            wakes = state == "off" and not MEMORY.is_file()         # nobody has switched it off: a new user expects it to begin now
            await decky.emit("login", event | ({"wakes": True} if wakes else {}))
            if wakes:
                await self.switch(True)
            elif state in ("awake", "waking", "failed"):
                await ask("start")              # the running brain still has the old sign-in, or none

    async def hands_done(self, number: int, result: dict | None, error: str) -> None:
        """The frontend has done a piece of work, or could not."""
        if self._writer:
            reply = {"id": number, "error": error} if result is None else {"id": number, "result": result}
            with suppress(ConnectionError):
                self._writer.write(json.dumps(reply).encode() + b"\n")
                await self._writer.drain()

    async def _work(self) -> None:
        """Stay connected to the brain and pass its wishes to the frontend, the only part that can talk to Steam."""
        while True:
            with suppress(OSError, ValueError):
                reader, self._writer = await asyncio.open_unix_connection(HUB)
                self._writer.write(b'{"role": "hands"}\n')
                while line := await reader.readline():
                    work = json.loads(line)
                    await decky.emit("hands", work.pop("id"), work.pop("do"), work)
            if self._writer:
                self._writer.close()
                self._writer = None
            await asyncio.sleep(2)

    async def _unload(self) -> None:
        if self._setup:
            self._setup.cancel()
        if self._hub:
            self._hub.cancel()
        await self.login_stop()
        await self.phone_key_stop()

    async def _main(self) -> None:
        """Bring it back after a restart of the Deck, if it was on. The user's session may need a moment."""
        self._hub = asyncio.create_task(self._work())
        for record in (PROGRAM.parent / "runtime/trace").glob("*.jsonl"):           # of the developer mode; the program does it as well, but it may be off
            with suppress(OSError):
                if time.time() - record.stat().st_mtime > 7 * 24 * 3600:
                    record.unlink()
        if PROGRAM.is_file() and (outdated() or (MEMORY.is_file() and await self.state() == "incomplete")):
            await self.setup()          # the plugin was updated, or SteamOS brought a new Python; starts it again afterwards
            return
        if not (MEMORY.is_file() and MEMORY.read_text() == "1"):
            return
        for _ in range(12):
            if await self.state() in ("awake", "waking", "missing"):
                return
            await ask("start")
            await asyncio.sleep(5)

    async def _uninstall(self) -> None:
        if PROGRAM.is_file():
            await ask("stop")
