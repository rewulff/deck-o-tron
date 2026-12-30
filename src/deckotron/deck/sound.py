"""Microphone and speaker through PipeWire's own command line tools. The microphone runs only while the button is held."""
import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress

from ..protocol import MIC_RATE

_RAW = ("--raw", "--channels=1", "--format=s16", "--latency=20ms")


async def _end(process) -> None:
    if process and process.returncode is None:
        with suppress(ProcessLookupError):
            process.terminate()
        await process.wait()


class Microphone:
    async def record(self) -> AsyncIterator[bytes]:
        process = await asyncio.create_subprocess_exec("pw-record", *_RAW, f"--rate={MIC_RATE}", "-", stdout=asyncio.subprocess.PIPE)
        rest = b""
        try:
            while block := await process.stdout.read(4096):
                block = rest + block
                even = len(block) // 2 * 2
                rest = block[even:]
                if even:
                    yield block[:even]
        finally:
            await _end(process)


class Speaker:
    def __init__(self) -> None:
        self._process = None

    async def start(self, rate: int) -> None:
        await self.stop()
        self._process = await asyncio.create_subprocess_exec("pw-cat", "--playback", *_RAW, f"--rate={rate}", "-", stdin=asyncio.subprocess.PIPE)

    async def play(self, pcm: bytes) -> None:
        with suppress(ConnectionError):
            self._process.stdin.write(pcm)
            await self._process.stdin.drain()

    async def finish(self) -> None:
        """Returns when everything has been heard."""
        with suppress(ConnectionError):
            self._process.stdin.close()
        await self._process.wait()

    async def stop(self) -> None:
        process, self._process = self._process, None
        await _end(process)
