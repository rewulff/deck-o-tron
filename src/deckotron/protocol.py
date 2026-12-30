"""Wire format between body and brain, version 1. See docs/protocol.md.

Text frames are JSON objects with a ``type``. Binary frames are audio in both directions:
a little-endian uint32 turn number followed by 16-bit mono PCM.
"""
import json
import struct
from dataclasses import dataclass, fields

VERSION = 1
MIC_RATE = 16000


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class Hello:
    v: int
    body: str


@dataclass(frozen=True)
class Press:
    turn: int


@dataclass(frozen=True)
class Release:
    turn: int


@dataclass(frozen=True)
class Played:
    turn: int


@dataclass(frozen=True)
class Confirm:
    """The answer to the ``ask`` with this ``id``, and to no other."""
    turn: int
    id: int
    yes: bool


@dataclass(frozen=True)
class Settings:
    """Change one setting."""
    name: str
    value: str


@dataclass(frozen=True)
class Audio:
    turn: int
    pcm: bytes


_TYPES = {"hello": Hello, "press": Press, "release": Release, "played": Played, "settings": Settings, "confirm": Confirm}


def decode(raw: str | bytes) -> Hello | Press | Release | Played | Settings | Confirm | Audio:
    if isinstance(raw, bytes):
        if len(raw) < 4 or len(raw) % 2:
            raise ProtocolError("broken audio frame")
        return Audio(struct.unpack_from("<I", raw)[0], raw[4:])
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ProtocolError("not JSON") from exc
    cls = _TYPES.get(data.get("type")) if isinstance(data, dict) else None
    if cls is None:
        raise ProtocolError("unknown message")
    values = {f.name: data.get(f.name) for f in fields(cls)}
    for field in fields(cls):
        if type(values[field.name]) is not field.type:  # bool is not an int here
            raise ProtocolError(f"{data['type']}.{field.name} is missing or has the wrong type")
    if values.get("turn", 0) < 0:
        raise ProtocolError("negative turn")
    return cls(**values)


def encode(kind: str, **values) -> str:
    return json.dumps({"type": kind, **values}, ensure_ascii=False)


def audio_frame(turn: int, pcm: bytes) -> bytes:
    return struct.pack("<I", turn) + pcm
