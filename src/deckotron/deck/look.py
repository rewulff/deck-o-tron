"""One picture of the running game, for a question about it. Standard library plus gamescopectl and GStreamer, which SteamOS ships.

`gamescopectl screenshot` gives the bare game without our eyes and leaves nothing among the user's Steam screenshots.
Side effects: one picture for a moment in the user's runtime directory, which is memory and not the disk; it is deleted before this returns.
"""
import asyncio
import os
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path

from . import status

WAIT_S = 3
PNG_END = b"IEND\xaeB`\x82"


class Screen:
    def game(self) -> str | None:
        """The game in front, None for Steam's own interface: that may show names, chats or codes and is never looked at."""
        appid = status.properties().get("GAMESCOPE_FOCUSED_APP", 0)
        return None if appid in (0, status.STEAM_UI) else status.library(Path.home()).get(appid, "the game")

    async def take(self) -> tuple[bytes, str]:
        """The picture and its type."""
        folder = Path(tempfile.mkdtemp(prefix="deck-o-tron-look-", dir=os.environ.get("XDG_RUNTIME_DIR")))
        try:
            png = await _capture(folder / "game.png")
            return (jpeg, "image/jpeg") if (jpeg := await _smaller(folder / "game.png")) else (png, "image/png")
        finally:
            shutil.rmtree(folder, ignore_errors=True)


async def _run(*command: str) -> bytes:
    process = await asyncio.create_subprocess_exec(*command, env={"GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0", **os.environ},
                                                   stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        return (await asyncio.wait_for(process.communicate(), WAIT_S))[0]
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def _capture(file: Path) -> bytes:
    """gamescope writes the file a moment after the command has ended, so wait until it is complete."""
    await _run("gamescopectl", "screenshot", str(file))
    async with asyncio.timeout(WAIT_S):
        while True:
            with suppress(OSError):
                if (png := file.read_bytes()).endswith(PNG_END):
                    return png
            await asyncio.sleep(0.03)


async def _smaller(file: Path) -> bytes:
    """As JPEG, a fraction of the size; empty if GStreamer cannot do it."""
    with suppress(OSError, TimeoutError):
        jpeg = await _run("gst-launch-1.0", "-q", "filesrc", f"location={file}", "!", "pngdec", "!", "videoconvert", "!",
                          "jpegenc", "quality=85", "!", "fdsink")
        if jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9"):
            return jpeg
    return b""
