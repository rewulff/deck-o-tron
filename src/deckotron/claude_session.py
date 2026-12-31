"""One long-lived, isolated `claude` process behind a small interface.

Isolation is a hard rule: no user settings, no built-in tools, only
our MCP server, an empty working directory outside any repository, stdin attached. If the process ever
reports a tool that is not ours, it is killed before any of its output is used.

Side effects: uses the logged-in Claude subscription. No session is saved to disk.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

SERVER = "deck"
# The model everything was tried with, by its full name, so that a new one does not change how the companion behaves overnight. When it is retired one
# day, the CLI goes on with the newest of its kind by itself, or with a larger one. For trying a new one: DECKOTRON_MODEL and the benches.
MODEL, INSTEAD = os.environ.get("DECKOTRON_MODEL") or "claude-haiku-5-5", "haiku,sonnet"
OUR_TOOLS = frozenset({"mcp__deck__deck_status", "mcp__deck__change_performance", "mcp__deck__undo_last_change", "mcp__deck__start_game",
                       "mcp__deck__stop_game", "mcp__deck__show_place", "mcp__deck__storage_report",
                       "mcp__deck__start_tour", "mcp__deck__game_trouble", "mcp__deck__decky_plugin", "mcp__deck__change_yourself",
                       "mcp__deck__look_at_screen", "mcp__deck__launch_options",
                       "mcp__deck__remember", "mcp__deck__forget"})
MAX_TURNS = 30      # then restart with a short memory, so the context stays small
MEMORY = 4          # exchanges carried over a restart
TURN_TIMEOUT_S = 150        # includes the time the user takes to confirm something
DRAIN_TIMEOUT_S = 3


class BrainError(RuntimeError):
    hint = "brain"          # the text in the locale file that says it to the user


class ModelGone(BrainError):
    """Neither our model nor one of the others can be used with this account and this version of the CLI."""
    hint = "model"


class ForbiddenTools(BrainError):
    pass


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class ToolUse:
    name: str


@dataclass(frozen=True)
class Done:
    usage: dict = field(default_factory=dict)


def find_claude(home: Path | None = None) -> str:
    """The CLI the user installed. The official installer cannot always create its launcher: on one Deck
    ~/.local/bin belongs to root because of another plugin, and only the versions folder is there."""
    home = home or Path.home()
    if found := shutil.which("claude", path=f"{home}/.local/bin:{os.environ.get('PATH', '')}"):
        return found
    versions = [p for p in (home / ".local/share/claude/versions").glob("*") if os.access(p, os.X_OK) and p.is_file()]
    if versions:
        return str(max(versions, key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)]))
    raise BrainError("the claude CLI is not installed")


def command(model: str, persona: str, executable: str | None = None, hub: str = "") -> list[str]:
    servers = {SERVER: {"type": "stdio", "command": sys.executable, "args": [str(Path(__file__).with_name("deck_tools.py"))],
                        "env": {"DECKOTRON_HUB": hub}}}
    return [executable or find_claude(), "-p", "--model", model, "--fallback-model", INSTEAD, "--effort", "low",
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--setting-sources", "", "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": servers}),
            "--tools", "", "--allowedTools", ",".join(sorted(OUR_TOOLS)), "--disable-slash-commands",
            "--system-prompt", persona, "--no-session-persistence"]


class ClaudeSession:
    def __init__(self, persona: str, *, model: str = MODEL, earlier: str = "", reminder: str = "",
                 hub: str = "", argv: list[str] | None = None,
                 on_limits: Callable[[dict], None] = lambda info: None, notes: Callable[[], str] | None = None) -> None:
        """``notes()`` gives what the model should know now; it goes along with a question only when it has changed. ``on_limits`` gets what the CLI reports about the subscription's limits, unasked, with every answer."""
        self._on_limits, self._notes, self._told = on_limits, notes, ""
        self._argv = argv or command(model, persona, hub=hub)
        self._earlier, self._reminder = earlier, reminder
        self._proc: asyncio.subprocess.Process | None = None
        self._cwd: tempfile.TemporaryDirectory | None = None
        self._turns = 0
        self._checked = False       # the process has said which tools it has, and they are ours
        self._pending = False       # a turn was sent whose result has not been read yet
        self._memory: deque[tuple[str, str]] = deque(maxlen=MEMORY)
        self._fresh = True

    async def warm(self, question: str) -> None:
        """Start the process and fill the prompt cache, so the first real answer is not the slow one."""
        async with aclosing(self._turn(question)) as turn:
            async for _ in turn:
                pass

    async def ask(self, text: str) -> AsyncIterator[Text | ToolUse | Done]:
        """Stream one answer. Closing the iterator early interrupts the model."""
        if self._turns >= MAX_TURNS:
            await self.close()
        answer = ""
        question = f"{text.lstrip('/ ')}{self._reminder}"
        notes = await asyncio.to_thread(self._notes) if self._notes else ""
        if self._proc is None or self._proc.returncode is not None:
            self._told = ""         # a new process knows nothing
        if notes != self._told:
            question, self._told = f"{notes}\n\n{question}", notes
        async with aclosing(self._turn(question)) as turn:  # a leading slash would be a CLI command
            async for event in turn:
                if isinstance(event, Text):
                    answer += event.text
                if isinstance(event, Done):
                    self._memory.append((text, answer))
                yield event

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
            self._cwd.cleanup()

    # -- internals --------------------------------------------------------
    async def _start(self) -> None:
        await self.close()
        self._cwd = tempfile.TemporaryDirectory(prefix="deck-o-tron-brain-")
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, cwd=self._cwd.name, limit=2**24)
        except OSError as exc:
            self._cwd.cleanup()
            raise BrainError(f"cannot start claude: {exc}") from exc
        self._turns, self._pending, self._fresh = 0, False, True

    async def _turn(self, text: str) -> AsyncIterator[Text | ToolUse | Done]:
        if self._pending:
            await self._drain()
        if self._proc is None or self._proc.returncode is not None:
            await self._start()
        if self._fresh and self._memory:
            lines = "\n".join(f"- {q}\n  {a}" for q, a in self._memory)
            text = f"{self._earlier}\n{lines}\n\n{text}"
        self._fresh = False
        finished = self._checked = False
        # The CLI replaces "@/some/file" in a question by what is in that file, even without any tools. A note, a title or a text read somewhere could
        # say that, so no @ ever reaches it from here, nor a character that Unicode counts as
        # the same one, in case a later version folds them. (Answers of our tools and the system prompt are not expanded; tried.)
        await self._send({"type": "user", "message": {"role": "user", "content": re.sub("[@\ufe6b\uff20]", "(at)", text)}})
        self._pending = True
        self._turns += 1
        try:
            async with asyncio.timeout(TURN_TIMEOUT_S):
                while True:
                    event = await self._read()
                    kind = event.get("type")
                    if kind == "system" and event.get("subtype") == "init":
                        await self._check(event)
                    elif kind == "stream_event":
                        if not self._checked:       # no word of a process that has not said which tools it has
                            await self.close()
                            raise ForbiddenTools("claude did not say which tools it has")
                        inner = event["event"]
                        block, delta = inner.get("content_block", {}), inner.get("delta", {})
                        if block.get("type") == "tool_use":
                            yield ToolUse(block["name"])
                        elif delta.get("type") == "text_delta":
                            yield Text(delta["text"])
                    elif kind == "system" and event.get("subtype") == "model_fallback":
                        log.warning("model %s: %s, another one answers", event.get("original_model"), event.get("trigger"))
                    elif kind == "rate_limit_event":
                        self._on_limits(event.get("rate_limit_info") or {})
                    elif kind == "result":
                        finished, self._pending = True, False
                        if event.get("is_error"):
                            why = str(event.get("result") or event.get("subtype"))
                            raise (ModelGone if "selected model" in why else BrainError)(why)
                        yield Done(event.get("usage") or {})
                        return
        except TimeoutError as exc:
            await self.close()
            raise BrainError("the model took too long") from exc
        finally:
            if not finished and self._proc and self._proc.returncode is None:
                self._interrupt()

    async def _check(self, init: dict) -> None:
        self._checked = isinstance(init.get("tools"), list) and isinstance(init.get("mcp_servers"), list)
        tools = set(init.get("tools", []))
        servers = {s.get("name") for s in init.get("mcp_servers", [])}
        if not tools <= OUR_TOOLS or not servers <= {SERVER}:
            await self.close()
            raise ForbiddenTools(f"unexpected tools {sorted(tools - OUR_TOOLS)} or servers {sorted(servers - {SERVER})}")
        source = init.get("apiKeySource", "none")
        if self._turns == 1 and source != "none":       # allowed (we must not restrict how a user signs in), but it costs money
            log.warning("claude uses an API key (%s), not a subscription: this is billed per token", source)
        if tools != OUR_TOOLS:
            log.warning("tool server not available: %s", init.get("mcp_servers"))

    async def _send(self, message: dict) -> None:
        try:
            self._proc.stdin.write(json.dumps(message).encode() + b"\n")
            await self._proc.stdin.drain()
        except (ConnectionError, RuntimeError) as exc:
            await self.close()
            raise BrainError("claude is gone") from exc

    async def _read(self) -> dict:
        line = await self._proc.stdout.readline()
        if not line:
            await self.close()
            raise BrainError("claude ended unexpectedly")
        return json.loads(line)

    def _interrupt(self) -> None:
        request = {"type": "control_request", "request_id": f"stop-{self._turns}", "request": {"subtype": "interrupt"}}
        with suppress(ConnectionError, RuntimeError):
            self._proc.stdin.write(json.dumps(request).encode() + b"\n")

    async def _drain(self) -> None:
        """Skip what is left of an interrupted turn; restart if it does not end."""
        self._pending = False
        try:
            async with asyncio.timeout(DRAIN_TIMEOUT_S):
                while self._proc and (await self._read()).get("type") != "result":
                    pass
        except (TimeoutError, BrainError):
            log.warning("interrupted turn did not end, restarting claude")
            await self.close()
