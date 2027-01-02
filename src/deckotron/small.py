"""Small models need to be asked differently: one step at a time, with short instructions, and with settings that fit them.

Whether a model is small is read from its name ("qwen3.5:4b", "gemma-4-E4B-it"): no address says it in a common way. A name without a size ("gemma4:latest") counts as large;
the switch "Small model" in the menu has the last word (``which_brain.Which.small``).
"""
import json
import re
from pathlib import Path

LARGEST = 12            # billions of parameters
NOT_THINKING = {"reasoning_effort": "none"}         # Ollama takes "low" for a wish to think: 375 tokens for two short sentences (2026-12-31)
SIZE = r"(?<![a-z0-9.])e?(\d+(?:\.\d+)?)b(?![a-z0-9])"           # also used by the menu, so it has to mean the same in JavaScript; not the active part of a mixture ("35B-A3B"), not "4bit"
_SETTINGS = {part: values for part, values in json.loads(Path(__file__).with_name("small_models.json").read_text(encoding="utf-8")).items() if part != "_"}


def is_small(model: str) -> bool:
    sizes = [float(size) for size in re.findall(SIZE, model.lower())]
    return bool(sizes) and max(sizes) <= LARGEST


def settings(model: str, small: bool | None = None) -> dict:
    """What a request to this small model takes on top. One that we have not measured is only told not to think, in the word that Ollama wants.
    ``small``: what the user says about it, None if only the name tells."""
    name = re.sub(r"[^a-z0-9]", "", model.lower())
    return NOT_THINKING | next((values for part, values in _SETTINGS.items() if part in name), {}) if (is_small(model) if small is None else small) else {}


def tuned(body: dict, values: dict) -> dict:
    """The request with these settings."""
    if not values:
        return body
    fixed = body.get("tool_choice") == "required" or "response_format" in body
    more = {name: value for name, value in values.items() if name not in ("system", "choose")} | (values.get("choose", {}) if fixed else {})
    body = {name: value for name, value in (body | more).items() if value is not None}
    if first := values.get("system"):
        start, *rest = body["messages"]
        body["messages"] = [start | {"content": f"{first}\n\n{start['content']}"}, *rest]
    return body
