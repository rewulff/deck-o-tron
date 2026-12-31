"""The other end of the developer mode: a computer in the home network that collects the record and offers versions that are not published yet.

The user types its address with a code once ("10.0.0.5:8124/k7m2-9xqp-4trd"). The code itself never crosses the network. Both sides prove with it that they know it, so nobody else can
slip in a version or a record. The record goes over the home network readable, as it would to any server at home without a certificate.

Side effects: keeps address and code in ``<runtime>/workshop.json``, which only the user can read. While the developer mode is on, a thread sends what is new in
``<runtime>/trace`` to that address, and to no other; what cannot be sent now is sent later. Installs nothing: a new version is offered in the menu, and Decky asks.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import urllib.error
import urllib.request
from contextlib import suppress
from pathlib import Path

log = logging.getLogger(__name__)

EVERY_S, PIECE = 3, 400_000
WRITTEN = re.compile(r"(?:http://)?([A-Za-z0-9.-]+:\d{2,5})/([A-Za-z0-9-]{8,40})/?")


def sign(code: str, *parts: str | bytes) -> str:
    """Proof that somebody knows the code, for exactly these parts."""
    proof = hmac.new(code.encode(), digestmod=hashlib.sha256)
    for part in parts:
        part = part.encode() if isinstance(part, str) else part
        proof.update(len(part).to_bytes(8, "big") + part)
    return proof.hexdigest()


def stored(runtime: Path) -> dict:
    with suppress(OSError, ValueError):
        kept = json.loads((runtime / "workshop.json").read_text())
        if isinstance(kept, dict) and all(isinstance(kept.get(name), str) for name in ("address", "code", "device")):
            return kept
    return {}


def _device(runtime: Path) -> str:
    with suppress(OSError, ValueError, AttributeError):
        device = json.loads((runtime / "workshop.json").read_text()).get("device")
        return device if isinstance(device, str) and re.fullmatch(r"[0-9a-f]{6}", device) else ""
    return ""


def _ask(url: str, data: bytes | None = None, headers: dict | None = None) -> bytes:
    from .harness import NoRedirect
    with urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url, data, headers or {}), timeout=6) as reply:
        return reply.read(100_000)


def latest(kept: dict) -> dict | None:
    """{"version", "url", "sha256"} of what the computer offers, or None if it has nothing. ValueError with a key of the locale file."""
    fresh = secrets.token_hex(8)            # so that an old answer cannot be played again
    try:
        told = json.loads(_ask(f"{kept['address']}/latest?{fresh}"))
        if not hmac.compare_digest(sign(kept["code"], "latest", fresh, told["offer"]), told["sign"]):
            raise ValueError
        offer = json.loads(told["offer"])
        if not offer:
            return None
        if not re.fullmatch(r"\d+\.\d+\.\d+", offer["version"]) or not re.fullmatch(r"[0-9a-f]{64}", offer["sha256"]) or not re.fullmatch(r"[\w.-]+\.zip", offer["file"]):
            raise ValueError
        return {"version": offer["version"], "sha256": offer["sha256"], "url": f"{kept['address']}/{offer['file']}"}
    except (urllib.error.URLError, OSError):
        raise ValueError("workshop_unreached") from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("workshop_wrong_code") from None


def connect(runtime: Path, typed: str) -> None:
    """Try what was typed and keep it. An empty text ends the connection. ValueError with a key of the locale file."""
    from .harness import allowed
    file = runtime / "workshop.json"
    if not typed.strip():
        if (device := _device(runtime)) and file.exists():
            file.write_text(json.dumps({"device": device}))          # so that the same Deck is the same the next time
        return
    found = WRITTEN.fullmatch(typed.strip())
    if not found or not allowed(address := f"http://{found[1]}"):
        raise ValueError("workshop_bad_address")
    kept = {"address": address, "code": found[2].lower().replace("-", ""), "device": _device(runtime) or secrets.token_hex(3), "sent": {}}
    latest(kept)
    file.unlink(missing_ok=True)
    with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(json.dumps(kept))


def send(runtime: Path) -> bool:
    """Send the next pieces of the record; whether everything is there now. The computer says how much it has, so nothing is lost or doubled."""
    if not (kept := stored(runtime)):
        return True
    done = kept.get("sent") if isinstance(kept.get("sent"), dict) else {}
    files, before = sorted((runtime / "trace").glob("*.jsonl")), dict(done)
    done = {file.name: done.get(file.name, 0) for file in files}
    try:
        if all(file.stat().st_size <= done[file.name] for file in files):
            return True
        latest(kept)            # it has to prove first that it knows the code: in another network anybody may sit at this address
        for file in files:
            while file.stat().st_size > done[file.name]:
                with file.open("rb") as record:
                    record.seek(done[file.name])
                    piece = record.read(PIECE)
                at = str(done[file.name])
                told = json.loads(_ask(f"{kept['address']}/record", piece, {"X-Device": kept["device"], "X-File": file.name, "X-At": at,
                                                                             "X-Sign": sign(kept["code"], "record", kept["device"], file.name, at, piece)}))
                if told["size"] == done[file.name]:
                    raise ValueError("nothing was taken")
                done[file.name] = int(told["size"])
        return True
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.info("the record waits: %s", type(exc).__name__)
        return False
    finally:
        if done != before and stored(runtime).get("code") == kept["code"]:
            with suppress(OSError):
                part = runtime / "workshop.part"
                part.unlink(missing_ok=True)
                with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                    out.write(json.dumps(kept | {"sent": done}))
                part.replace(runtime / "workshop.json")


def start(runtime: Path, is_on) -> None:
    """Send in the background for as long as the program runs and the developer mode is on."""
    def work() -> None:
        wait, pause = EVERY_S, threading.Event()
        while not pause.wait(wait):
            wait = EVERY_S if not is_on() or send(runtime) else min(wait * 2, 60)
    threading.Thread(target=work, daemon=True, name="workshop").start()
