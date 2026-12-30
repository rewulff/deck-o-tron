"""The Deck's back buttons, read from the controller's raw reports. Works beside Steam Input and changes nothing.

SteamOS lets the logged-in user read the device. The game still receives the button if it uses it.
"""
import asyncio
import os
import struct
from collections.abc import AsyncIterator
from pathlib import Path

VENDOR = "28DE:00001205"
BITS = {"L5": (8, 15), "R5": (8, 16), "L4": (12, 9), "R4": (12, 10), "View": (8, 12)}        # offset of a 32-bit field, bit
# What the user can choose to talk with. The last one is for games that use the back buttons themselves: nothing counts then
# unless the View button (top left, two overlapping windows) is held as well.
TALK = ("L5", "R5", "L4", "R4", "View+L5")


def split(talk: str) -> tuple[bool, str]:
    """Whether the View button is needed, and the button to hold."""
    return talk.startswith("View+"), talk.removeprefix("View+")


def answers(talk: str) -> tuple[str, str]:
    """Buttons for Yes and No: the left and the right one of the pair that is not used for talking."""
    return ("L5", "R5") if talk in ("L4", "R4") else ("L4", "R4")


def shown(button: str, talk: str) -> str:
    """How a button is written on screen."""
    return f"⧉+{button}" if split(talk)[0] else button


def pressed(report: bytes, name: str) -> bool | None:
    """Whether the button is down; None if this is not a state report."""
    if len(report) < 16 or report[0] != 1 or report[2] != 9:
        return None
    offset, bit = BITS[name]
    return bool(struct.unpack_from("<I", report, offset)[0] >> bit & 1)


def devices() -> list[Path]:
    """Every raw device of the built-in controller. Only one of them reports; which one can change."""
    found = []
    for node in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        if VENDOR.lower() in (node / "device/uevent").read_text().lower():
            found.append(Path("/dev") / node.name)
    return found


async def changes() -> AsyncIterator[tuple[str, bool]]:
    """Yields (button, True) when a back button goes down and (button, False) when it comes up. Raises OSError if the controller is not readable."""
    loop, queue = asyncio.get_running_loop(), asyncio.Queue()
    files = [os.open(path, os.O_RDONLY | os.O_NONBLOCK) for path in devices()]
    if not files:
        raise OSError("no Steam Deck controller found")

    def read(fd: int) -> None:
        try:
            report = os.read(fd, 128)
            queue.put_nowait({name: pressed(report, name) for name in BITS})
        except BlockingIOError:
            pass
        except OSError as exc:          # the controller disappears while the Deck sleeps
            loop.remove_reader(fd)
            queue.put_nowait(exc)

    for fd in files:
        loop.add_reader(fd, read, fd)
    down = dict.fromkeys(BITS, False)
    try:
        while True:
            now = await queue.get()
            if isinstance(now, OSError):
                raise now
            for name, state in now.items():
                if state is not None and state != down[name]:
                    down[name] = state
                    yield name, state
    finally:
        for fd in files:
            loop.remove_reader(fd)
            os.close(fd)
