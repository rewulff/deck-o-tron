"""Sign in to Claude with the unmodified Claude Code CLI, for a screen without a terminal.

``claude auth login`` does everything: it makes the links, waits for the browser and keeps the credentials. We only show its links
and hand a typed code on to it. We never see a password or token, and neither links nor code are written anywhere.

``login`` speaks JSON lines on stdout: {"event": "links", "deck": …, "phone": …}, then {"event": "problem", "text": …} as often as a
code is refused, and at the end {"event": "done", "ok": …, "text": …}. A line on stdin is a code.
"""
import asyncio
import json
import os
import re
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from .claude_session import BrainError, find_claude

GIVE_UP_S = 900
INSTALLER = "https://claude.ai/install.sh"
PROMPT = "Paste code here if prompted >"


def genuine(link: str) -> bool:
    """Only Anthropic's own pages are ever shown or opened."""
    parts = urlsplit(link)
    host = parts.hostname or ""
    return parts.scheme == "https" and any(host == site or host.endswith("." + site) for site in ("claude.ai", "claude.com", "anthropic.com"))


async def account(executable: str | None = None) -> dict:
    """Whether the CLI is there and who is signed in, for the user's own menu only: it is neither logged nor sent anywhere.

    ``who`` is the e-mail address, ``plan`` what the CLI calls the subscription ("pro", "max", "team" …); both may be empty."""
    try:
        told = await _status(executable or find_claude())
    except (BrainError, OSError):
        return {"installed": False, "signed_in": False}
    if told.get("loggedIn") is True:
        return {"installed": True, "signed_in": True, "who": str(told.get("email") or ""), "plan": str(told.get("subscriptionType") or "")}
    return {"installed": True, "signed_in": False}


async def _status(executable: str) -> dict:
    """What the CLI says about the sign-in; empty if that cannot be read."""
    process = await asyncio.create_subprocess_exec(executable, "auth", "status", "--json",
                                                   stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await process.communicate()
    with suppress(ValueError):
        if isinstance(told := json.loads(out), dict):
            return told
    return {}


async def _run(*command: str) -> tuple[bool, str]:
    process = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        said, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
    return process.returncode == 0, said.decode(errors="replace").strip()


async def logout(executable: str | None = None) -> int:
    """The CLI's own sign-out. It counts only if the CLI says plainly afterwards that nobody is signed in."""
    try:
        async with asyncio.timeout(30):
            executable = executable or find_claude()
            _, said = await _run(executable, "auth", "logout")
            if (await _status(executable)).get("loggedIn") is False:
                return 0
    except (BrainError, OSError, TimeoutError) as exc:
        said = str(exc) or "it took too long"
    print(f"still signed in: {said[-200:]}", file=sys.stderr)
    return 1


async def install(url: str = INSTALLER) -> int:
    """Anthropic's own installer, fetched from Anthropic and run unchanged, as "curl … | bash" would. Only after the user pressed a button.

    Side effects: installs Claude Code into the home directory. Its last step, a launcher in ~/.local/bin, fails if another plugin made
    that folder as root; the program itself is complete then, so what counts is whether it can be found."""
    with tempfile.TemporaryDirectory(prefix="deck-o-tron-claude-") as folder:
        script = Path(folder) / "install.sh"
        try:
            async with asyncio.timeout(GIVE_UP_S):
                fetched, said = await _run("curl", "-fsSL", "--max-time", "60", "-o", str(script), url)
                if not fetched:
                    print(f"Claude Code could not be fetched: {said}", file=sys.stderr)
                    return 1
                _, said = await _run("bash", str(script))
        except (OSError, TimeoutError) as exc:
            print(f"Claude Code could not be installed: {exc}", file=sys.stderr)
            return 1
    try:
        find_claude()
    except BrainError:
        print(said[-400:] or "the installer did not say why it failed", file=sys.stderr)
        return 1
    return 0


def limits(info: dict) -> dict:
    """{"five_hour": {"used": 0.12, "resets": …}, "seven_day": …} from what the CLI reports; whatever is missing or odd is left out.

    ``unifiedWindows`` is not in the documentation (seen in 2.1.358), the single window next to it is."""
    windows = info.get("unifiedWindows")
    if not isinstance(windows, dict):
        windows = {info.get("rateLimitType"): info}
    return {name: {"used": float(window["utilization"]), "resets": int(window["resetsAt"])} for name in ("five_hour", "seven_day")
            if isinstance(window := windows.get(name), dict)
            and all(isinstance(window.get(key), int | float) for key in ("utilization", "resetsAt"))}


def note_limits(file: Path, info: dict) -> None:
    """Keep the latest state for the menu. Side effect: writes ``file``."""
    if known := limits(info):
        with suppress(OSError):
            part = file.with_suffix(".part")
            part.write_text(json.dumps(known))
            part.replace(file)


def noted_limits(file: Path, now: float | None = None) -> dict:
    """The state after the last answer. A window that has been reset since says nothing any more."""
    now = time.time() if now is None else now
    with suppress(OSError, ValueError, TypeError, KeyError, AttributeError):
        return {name: window for name, window in json.loads(file.read_text()).items() if window["resets"] > now}
    return {}


def tell(**event) -> None:
    print(json.dumps(event, ensure_ascii=False), flush=True)


async def login(codes: asyncio.StreamReader | None = None, executable: str | None = None, say=tell) -> int:
    codes = codes or await _stdin()
    with tempfile.TemporaryDirectory(prefix="deck-o-tron-login-") as folder:
        # The CLI opens a browser through $BROWSER. Ours only notes the link, which returns to the CLI without a code.
        note, browser = Path(folder) / "link", Path(folder) / "browser"
        browser.write_text(f'#!/bin/sh\nprintf %s "$1" > "{note}.part" && mv "{note}.part" "{note}"\n')
        browser.chmod(0o700)
        try:
            process = await asyncio.create_subprocess_exec(
                executable or find_claude(), "auth", "login", env={**os.environ, "BROWSER": str(browser)},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        except (BrainError, OSError) as exc:
            say(event="done", ok=False, text=str(exc))
            return 1

        async def hand_on() -> None:
            while line := await codes.readline():
                process.stdin.write(line.strip() + b"\n")
                with suppress(ConnectionError):
                    await process.stdin.drain()
            process.terminate()         # whoever asked is gone

        async def listen() -> str:
            said, shown = "", False
            while block := await process.stdout.read(4096):
                said += block.decode(errors="replace")
                if not shown and (link := re.search(r"https://\S+(?=\s)", said)):
                    deck = await _wait_for(note)
                    phone = link[0]
                    if not genuine(phone):
                        process.terminate()
                        return "unexpected link"
                    say(event="links", phone=phone, deck=deck if genuine(deck) else "")
                    said, shown = "", True
                elif shown and "\n" in said:
                    *lines, said = said.replace(PROMPT, "").split("\n")
                    text = " ".join(line.strip() for line in lines if line.strip())
                    if text and process.returncode is None:
                        last = text
                        with suppress(TimeoutError):        # the last words before it ends are the result, not a problem
                            await asyncio.wait_for(asyncio.shield(ended), 0.5)
                            return last
                        say(event="problem", text=text)
            return said.replace(PROMPT, "").strip()

        ended = asyncio.create_task(process.wait())
        helper = asyncio.create_task(hand_on())
        try:
            async with asyncio.timeout(GIVE_UP_S):
                text = await listen()
                code = await asyncio.shield(ended)
        except TimeoutError:
            text, code = "timed out", 1
        finally:
            helper.cancel()
            if process.returncode is None:
                process.kill()
                await ended
        say(event="done", ok=code == 0, text=text)
        return 0 if code == 0 else 1


async def _wait_for(note: Path) -> str:
    for _ in range(30):
        with suppress(OSError):
            return note.read_text().strip()
        await asyncio.sleep(0.1)
    return ""


async def _stdin() -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    return reader
