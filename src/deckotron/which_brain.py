"""Which brain thinks: Claude Code (unless chosen otherwise), OpenAI with an account of the user, or an address of their own that speaks the same protocol.

Side effects: keeps kind, address and model in ``brain.json`` and the key in ``brain.key``, which only the user of the Deck can read. The key is never
printed, logged or shown again. It belongs to one address and is used for no other; going back to Claude Code for a while keeps both.
"""
import json
import os
import urllib.error
import urllib.request
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

KINDS, OPENAI = ("claude", "openai", "own"), "https://api.openai.com/v1"


@dataclass(frozen=True)
class Which:
    kind: str = "claude"
    address: str = ""
    model: str = ""

    @property
    def place(self) -> str:
        """Where the words go, for the texts that say so."""
        return {"claude": "Anthropic", "openai": "OpenAI"}.get(self.kind) or urlsplit(self.address).hostname or "?"


def _stored(runtime: Path) -> dict:
    with suppress(OSError, ValueError):
        stored = json.loads((runtime / "brain.json").read_text(encoding="utf-8"))
        return stored if isinstance(stored, dict) else {}
    return {}


def _which(values: object) -> Which:
    with suppress(TypeError, ValueError, KeyError):
        which = Which(**{name: values[name] for name in ("kind", "address", "model")})
        if which.kind in KINDS and all(isinstance(value, str) for value in asdict(which).values()):
            return which
    return Which()


def load(runtime: Path) -> Which:
    return _which(_stored(runtime))


def last(runtime: Path) -> Which:
    """The brain that was not Claude Code, now or before: what the menu offers again."""
    stored = _stored(runtime)
    return _which(stored if stored.get("kind") != "claude" else stored.get("last"))


def known(runtime: Path, address: str) -> list[str]:
    """Models that were used at this address before: some gateways do not say what they have."""
    names = _stored(runtime).get("known")
    names = names.get(address) if isinstance(names, dict) else None
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


def key_file(runtime: Path, address: str) -> Path | None:
    """The key, if there is one for this very address."""
    file = runtime / "brain.key"
    return file if address and _stored(runtime).get("key_for") == address and file.exists() else None


def save(runtime: Path, which: Which, key: str | None = None) -> None:
    """``key``: a new one, "" for none, None to leave it as it is. One that was meant for another address is thrown away when there is a new address."""
    runtime.mkdir(parents=True, exist_ok=True)
    before, file = last(runtime), runtime / "brain.key"
    names = _stored(runtime).get("known")
    names = names if isinstance(names, dict) else {}
    if which.model:
        names[which.address] = [which.model, *(n for n in known(runtime, which.address) if n != which.model)][:12]
    key_for = _stored(runtime).get("key_for", "")
    if which.kind == "claude":
        kept = before
    else:
        kept = which
        if key is None and key_for != which.address:
            key = ""
        if key is not None:
            file.unlink(missing_ok=True)
            key_for = which.address if key.strip() else ""
            if key.strip():
                with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
                    out.write(key.strip())
    part = runtime / "brain.json.part"
    part.write_text(json.dumps(asdict(which) | {"last": asdict(kept), "key_for": key_for, "known": names}), encoding="utf-8")
    part.replace(runtime / "brain.json")


def tidy(kind: str, address: str, model: str) -> Which:
    """What the user has typed, or ValueError with a key of the locale file."""
    from .harness import allowed
    if kind == "claude":
        return Which()
    address = OPENAI if kind == "openai" else address.strip().rstrip("/").removesuffix("/chat/completions")
    if kind not in KINDS or not allowed(address):
        raise ValueError("brain_bad_address")
    if not urlsplit(address).path:
        address += "/v1"
    return Which(kind, address, model.strip())


def models(which: Which, key: Path | None) -> list[str]:
    """What the address offers. ValueError with a key of the locale file if it does not answer."""
    from .harness import NoRedirect
    request = urllib.request.Request(which.address + "/models", headers={"Authorization": f"Bearer {key.read_text().strip()}"} if key else {})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10) as reply:
            if names := sorted(str(m["id"]) for m in json.load(reply)["data"]):
                return names
            raise ValueError            # a gateway may answer with an empty list
    except urllib.error.HTTPError as exc:
        raise ValueError("brain_bad_key" if exc.code in (401, 403) else "brain_no_list") from None
    except OSError:
        raise ValueError("brain_unreached") from None
    except (ValueError, KeyError, TypeError):
        raise ValueError("brain_no_list") from None
