"""Claude through Anthropic's own API with a key of the user: the loop and the checks of ``harness.py``, spoken in the language of the Messages API.

Without Anthropic's SDK, like the rest of the harness: it would bring compiled packages for every Python that SteamOS may bring, for one request in one form.
Side effects: as in ``harness.py``. The key goes to the address it belongs to, in the header ``x-api-key``.
"""
import json
import urllib.request

from .claude_session import BrainError
from .harness import ROUNDS, Busy, HarnessSession

HEADERS = {"anthropic-version": "2023-06-01"}
# Low is enough for two short sentences. The oldest models that are still served do not know the word.
EFFORT = ({"output_config": {"effort": "low"}}, {})
MOST = 4000             # tokens of one answer, thoughts included: somebody pays for them
KEEP = {"type": "ephemeral", "ttl": "1h"}           # persona and tools are the same for every question, and between two of them more than five minutes may pass


class Declined(BrainError):
    """The model does not want to answer this."""
    hint = "declined"


def _parts(content) -> list[dict]:
    """The content of one message, in Anthropic's blocks."""
    if isinstance(content, str) or content is None:
        return [{"type": "text", "text": content}] if content and content.strip() else []
    parts = []
    for part in content:
        if part["type"] == "image_url":
            kind, _, data = part["image_url"]["url"].partition(";base64,")
            parts.append({"type": "image", "source": {"type": "base64", "media_type": kind.removeprefix("data:"), "data": data}})
        else:
            parts += _parts(part["text"])
    return parts


def translated(messages: list[dict], answers: dict[str, list]) -> list[dict]:
    """The talk as Anthropic wants it. ``answers``: what the model itself sent before it called a tool, by the number of the call. Its thoughts are among it, and
    they have to come back exactly as they were."""
    out: list[dict] = []
    for message in messages:
        role, blocks = "assistant" if message["role"] == "assistant" else "user", _parts(message.get("content"))
        if message["role"] == "tool":
            blocks = [{"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}]
        elif calls := message.get("tool_calls"):
            blocks = answers.get(calls[0]["id"]) or blocks + [
                {"type": "tool_use", "id": c["id"], "name": c["function"]["name"], "input": _values(c["function"]["arguments"])} for c in calls]
        blocks = blocks or [{"type": "text", "text": "…"}]         # an empty message is refused
        if out and out[-1]["role"] == role:
            blocks = out.pop()["content"] + blocks
        if role == "user":          # what tools said has to stand first
            blocks = sorted(blocks, key=lambda block: block["type"] != "tool_result")
        out.append({"role": role, "content": blocks})
    return out


def _values(arguments: str) -> dict:
    try:
        values = json.loads(arguments or "{}")
    except ValueError:
        return {}
    return values if isinstance(values, dict) else {}


class ClaudeApiSession(HarnessSession):
    PATH, LESS, MOST = "/messages", EFFORT, MOST

    def __init__(self, persona: str, **more) -> None:
        super().__init__(persona, **more)
        self._answers: dict[str, list] = {}
        self._parts: dict[int, dict] = {}           # of the answer that is arriving
        self._usage: dict = {}

    def _request(self, body: dict) -> urllib.request.Request:
        system, *talk = body["messages"]
        self._parts, self._usage = {}, {}
        self._own = system["content"] == self._system            # with another instruction its thoughts belong to another conversation and would be refused later
        tools = [{"name": t["function"]["name"], "description": t["function"]["description"], "input_schema": t["function"]["parameters"]} for t in body.get("tools") or self._offered]
        choice = "none" if "tools" not in body else "any" if body.get("tool_choice") == "required" else "auto"          # the tools stay in place in the last round, too
        asked = {"model": body["model"], "max_tokens": body["max_tokens"], "stream": True, "tools": tools, "tool_choice": {"type": choice},
                 "system": [{"type": "text", "text": system["content"], "cache_control": KEEP}], "messages": translated(talk, self._answers)}
        asked |= {name: body[name] for name in ("output_config", "thinking") if name in body}
        key = {"x-api-key": self._key_file.read_text().strip()} if self._key_file else {}
        return urllib.request.Request(self._url, json.dumps(asked).encode(), {"Content-Type": "application/json"} | HEADERS | key)

    def _about_thinking(self, said: bytes) -> bool:
        return b"effort" in said or b"output_config" in said

    def _delta(self, piece: dict) -> dict:
        """One event of the stream in the form of the others."""
        kind, at = piece.get("type"), piece.get("index", 0)
        if kind == "error":
            busy = (piece.get("error") or {}).get("type") in ("overloaded_error", "rate_limit_error")
            raise (Busy if busy else BrainError)("the answer was broken off")
        if kind == "message_start":
            self._usage |= (piece.get("message") or {}).get("usage") or {}
        if kind == "content_block_start":
            self._parts[at] = block = dict(piece["content_block"])
            if block["type"] == "tool_use":
                block["input"] = ""
                return {"tool_calls": [{"index": at, "id": block["id"], "function": {"name": block["name"], "arguments": ""}}]}
        if kind == "content_block_delta" and at in self._parts:
            what, block = piece["delta"], self._parts[at]
            for name, field in (("text_delta", "text"), ("thinking_delta", "thinking"), ("signature_delta", "signature")):
                if what["type"] == name:
                    block[field] = block.get(field, "") + what[field]
            if what["type"] == "text_delta":
                return {"content": what["text"]}
            if what["type"] == "input_json_delta" and block["type"] == "tool_use":
                block["input"] += what["partial_json"]
                return {"tool_calls": [{"index": at, "function": {"arguments": what["partial_json"]}}]}
        if kind == "message_delta":
            self._usage |= {name: value for name, value in (piece.get("usage") or {}).items() if value is not None}
            if (piece.get("delta") or {}).get("stop_reason") == "refusal":
                raise Declined("the model declined")
            self._remember()
            used = {name: self._usage.get(name) or 0 for name in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")}
            return {"usage": used | {"prompt_tokens": used["input_tokens"], "completion_tokens": used["output_tokens"]}}
        return {}

    def _remember(self) -> None:
        blocks = [block | {"input": _values(block["input"])} if block["type"] == "tool_use" else block for _, block in sorted(self._parts.items())]
        blocks = [block for block in blocks if block["type"] != "text" or block["text"].strip()]
        if self._own and (first := next((block["id"] for block in blocks if block["type"] == "tool_use"), None)):
            self._answers = dict([*self._answers.items(), (first, blocks)][-ROUNDS:])          # only those of the current question are asked for again
