"""Enter a long key with the phone: the Deck shows a QR code, the phone opens a small page of the Deck, the key is pasted there and sent.

The page comes without encryption, because nobody can give a Deck at home a certificate. So the QR code carries as many random bytes as a key can have letters (behind the #,
which a browser never sends), and the page mixes the key with them, each byte used once. Whoever listens in the network sees only noise. What this does not stop is somebody who
sits in the home network and changes the page on its way.

Side effects: while it runs, at most five minutes, a server listens in the home network. It knows one address with a random name, takes one key and is gone. The key is
printed as one JSON line for the plugin and written nowhere.
"""
import base64
import ipaddress
import itertools
import json
import re
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LONGEST, OPEN_S, TRIES = 256, 300, 20
STARTS = {"anthropic": "sk-ant-", "openai": "sk-"}
PAGES = {"anthropic": "https://platform.claude.com/settings/keys", "openai": "https://platform.openai.com/api-keys"}
KEY = re.compile(r"[\x21-\x7e]{8,256}")

PAGE = """<!doctype html><html lang="{lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Deck-o-Tron</title>
<style>body{{background:#14171c;color:#e8eaed;font:17px/1.45 system-ui,sans-serif;margin:0 auto;max-width:32rem;padding:24px}}h1{{font-size:22px}}a{{color:#7cc4ff}}
textarea,button{{box-sizing:border-box;width:100%;font:inherit;border-radius:10px;border:1px solid #444b55;padding:14px;margin:8px 0}}textarea{{background:#1f242b;color:inherit;height:7.5em;font-family:ui-monospace,monospace}}
button{{background:#1a9fff;color:#fff;border:0}}button:disabled{{opacity:.4}}#said{{min-height:3em}}small{{opacity:.7}}</style>
<h1>{title}</h1><p>{what}</p>{link}<textarea id="key" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" aria-label="{title}"></textarea>
<button id="send">{send}</button><p id="said" role="status"></p><small>{safe}</small>
<script nonce="{nonce}">
const text = {texts}, start = {start};
const pad = Uint8Array.from(atob(location.hash.slice(1).replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
history.replaceState(null, "", location.pathname);
const key = document.getElementById("key"), send = document.getElementById("send"), said = document.getElementById("said");
if (pad.length !== {longest}) {{ send.disabled = true; said.textContent = text.gone; }}
send.onclick = async () => {{
  const typed = key.value.replace(/\\s+/g, "");
  if (!/^[\\x21-\\x7e]{{8,{longest}}}$/.test(typed) || !typed.startsWith(start)) {{ said.textContent = text.wrong; return; }}
  send.disabled = true;
  const mixed = Array.from(typed, (c, i) => String.fromCharCode(c.charCodeAt(0) ^ pad[i])).join("");
  try {{
    const reply = await fetch(location.pathname, {{ method: "POST", body: btoa(mixed) }});
    said.textContent = reply.ok ? text.done : text.gone;
    if (reply.ok) key.value = "";
  }} catch {{ said.textContent = text.gone; }}
}};
</script></html>"""


def home_address() -> str:
    """Of the Deck in its network. OSError without one, or if it is a public one."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))         # sends nothing, only asks which way it would go
        address = probe.getsockname()[0]
    if not ipaddress.ip_address(address).is_private:
        raise OSError("not in a home network")
    return address


def receive(kind: str, texts: dict, language: str = "en", say=lambda **event: print(json.dumps(event), flush=True), address: str | None = None, open_s: float = OPEN_S) -> int:
    """Says {"event": "link", "link"} and then {"event": "key", "key"} or {"event": "ended"}."""
    pad, path, nonce = secrets.token_bytes(LONGEST), "/" + secrets.token_urlsafe(9), secrets.token_urlsafe(16)
    got, over, taken, tries = [], threading.Event(), threading.Lock(), itertools.count(1)
    name = {"anthropic": "Anthropic", "openai": "OpenAI"}.get(kind, "")
    page = PAGE.format(lang=language, title=texts["phone_title"], what=texts["phone_what"], send=texts["phone_send"], safe=texts["phone_safe"], nonce=nonce, longest=LONGEST,
                       link=f'<p><a href="{PAGES[kind]}" target="_blank" rel="noreferrer">{texts["phone_page"].replace("{place}", name)}</a></p>' if kind in PAGES else "",
                       start=json.dumps(STARTS.get(kind, "")), texts=json.dumps({"done": texts["phone_done"], "gone": texts["phone_gone"], "wrong": texts["phone_wrong"]})).encode()

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def _reply(self, code: int, body: bytes = b"") -> None:
            self.send_response(code)
            for header, value in {"Content-Type": "text/html; charset=utf-8", "Content-Length": str(len(body)), "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                  "X-Content-Type-Options": "nosniff",
                                  "Content-Security-Policy": f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                                                             "frame-ancestors 'none'"}.items():
                self.send_header(header, value)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self._reply(200, page) if self.path == path else self._reply(404)

        def do_POST(self) -> None:
            size = self.headers.get("Content-Length", "")
            if self.path != path or not size.isdigit() or int(size) > 2 * LONGEST:
                return self._reply(404)
            sent = self.rfile.read(int(size))
            with taken:             # one key only: the random bytes must not be used twice
                if over.is_set():
                    return self._reply(410)
                try:
                    mixed = base64.b64decode(sent, validate=True)
                    key = bytes(a ^ b for a, b in zip(mixed, pad, strict=False)).decode("ascii")
                except ValueError:
                    key = ""
                good = len(sent) and bool(KEY.fullmatch(key)) and len(mixed) == len(key) and key.startswith(STARTS.get(kind, ""))
                if good:
                    got.append(key)
                self._reply(200 if good else 422)
                if good or next(tries) >= TRIES:            # noise from somebody else in the network does not end it; the page itself sends only once
                    over.set()

        def log_message(self, *_) -> None:
            pass
    try:
        address = address or home_address()
        server = ThreadingHTTPServer((address, 0), Handler)
    except OSError:
        say(event="ended", problem="phone_no_network")
        return 1
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        say(event="link", link=f"http://{address}:{server.server_port}{path}#{base64.urlsafe_b64encode(pad).decode()}")
        over.wait(open_s)
    finally:
        server.shutdown()
        server.server_close()
    say(event="key", key=got[0]) if got else say(event="ended", problem="phone_ended")
    return 0 if got else 1
