#!/usr/bin/env python3
"""The computer at the other end of the developer mode: collects what Decks record and offers them our unpublished versions.

Usage: scripts/workshop.py [--port 8124] [--address IP] [--folder runtime/workshop]
       scripts/workshop.py --offer FILE.zip       puts a version there for the Decks (name: Deck-o-Tron-X.Y.Z.zip) and ends; a running one offers it at once
       scripts/workshop.py --self-test ADDRESS:PORT/CODE       read-only: is it there, does it know the code, does it turn strangers away; says PASS or FAIL
Side effects: listens in the home network until it is stopped. Writes below the folder: "code" (made once), records in "records/<device>/<day>.jsonl", the version on offer. A Deck
shows the version in its menu, and its user decides there. Records are deleted after 30 days. They contain what people have said to their Deck: the folder belongs to runtime/ and is never committed.
"""
import argparse
import hashlib
import hmac
import json
import re
import secrets
import shutil
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from deckotron.workshop import WRITTEN, latest, sign  # noqa: E402

KEPT_DAYS = 30
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"          # none that look alike


def code_of(folder: Path) -> str:
    file = folder / "code"
    if not file.exists():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        file.touch(mode=0o600)
        file.write_text("".join(secrets.choice(LETTERS) for _ in range(12)))
    return file.read_text().strip()


def offer(folder: Path) -> dict:
    zips = sorted((folder / "offer").glob("Deck-o-Tron-*.zip"))
    if not zips:
        return {}
    return {"version": zips[-1].stem.rpartition("-")[2], "file": zips[-1].name, "sha256": hashlib.sha256(zips[-1].read_bytes()).hexdigest()}


def put(folder: Path, file: Path) -> None:
    if not re.fullmatch(r"Deck-o-Tron-\d+\.\d+\.\d+\.zip", file.name):
        sys.exit("the name has to be Deck-o-Tron-X.Y.Z.zip")
    (folder / "offer").mkdir(parents=True, exist_ok=True)
    part = folder / "offer" / "new.part"
    shutil.copyfile(file, part)
    for old in (folder / "offer").glob("*.zip"):
        old.unlink()
    part.rename(folder / "offer" / file.name)


def tidy(folder: Path) -> None:
    for file in (folder / "records").rglob("*.jsonl"):
        if time.time() - file.stat().st_mtime > KEPT_DAYS * 86400:
            file.unlink()


def self_test(typed: str) -> bool:
    found, checks = WRITTEN.fullmatch(typed), {}
    if not found:
        sys.exit("ADDRESS:PORT/CODE, as the program shows it when it starts")
    kept = {"address": f"http://{found[1]}", "code": found[2].replace("-", "")}
    for name, code in (("it is there and knows the code", kept["code"]), ("it is not fooled by another code", "x" * 12)):
        try:
            checks[name] = (latest(kept | {"code": code}) or {}).get("version", "nothing on offer")
        except ValueError as no:
            checks[name] = str(no)
    try:
        urllib.request.urlopen(urllib.request.Request(kept["address"] + "/record", b"x"), timeout=6)
        refused = False
    except (urllib.error.URLError, OSError) as no:
        refused = getattr(no, "code", 0) == 403
    good = [not checks["it is there and knows the code"].startswith("workshop_"), checks["it is not fooled by another code"] == "workshop_wrong_code", refused]
    for text, passed in zip([f"{name}: {said}" for name, said in checks.items()] + ["a record without proof is refused"], good, strict=True):
        print("PASS" if passed else "FAIL", text)
    return all(good)


def serve(folder: Path, address: str, port: int, say=print) -> ThreadingHTTPServer:
    code, seen = code_of(folder), set()

    class Handler(BaseHTTPRequestHandler):
        timeout = 20

        def _reply(self, status: int, body: bytes = b"", kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path, _, fresh = self.path.partition("?")
            if self.client_address[0] not in seen:
                seen.add(self.client_address[0])
                say(f"{datetime.now():%H:%M:%S}  {self.client_address[0]} is there", flush=True)
            there = offer(folder)
            if path == "/latest" and re.fullmatch(r"[0-9a-f]{16}", fresh):
                said = json.dumps(there)
                self._reply(200, json.dumps({"offer": said, "sign": sign(code, "latest", fresh, said)}).encode())
            elif there and (path == "/" + there["file"] or path.lower() == "/deck-o-tron.zip"):         # the short name is for Decky's "install from URL", on a Deck that is not connected yet
                say(f"{datetime.now():%H:%M:%S}  {self.client_address[0]} fetches {there['file']}", flush=True)
                self._reply(200, (folder / "offer" / there["file"]).read_bytes(), "application/zip")
            else:
                self._reply(404)

        def do_POST(self) -> None:
            device, name, at, proof = (self.headers.get(f"X-{part}", "") for part in ("Device", "File", "At", "Sign"))
            size = self.headers.get("Content-Length", "")
            if self.path != "/record" or not size.isdigit() or int(size) > 1_000_000:
                return self._reply(404)
            piece = self.rfile.read(int(size))
            if not hmac.compare_digest(sign(code, "record", device, name, at, piece), proof):
                return self._reply(403)
            if not re.fullmatch(r"[0-9a-f]{6}", device) or not re.fullmatch(r"\d{4}-\d\d-\d\d\.jsonl", name) or not at.isdigit():
                return self._reply(400)
            file = folder / "records" / device / name
            file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            file.touch(mode=0o600)
            if file.stat().st_size == int(at):          # else it was sent before, or something is missing: the answer says where to go on
                with file.open("ab") as record:
                    record.write(piece)
            tidy(folder)
            self._reply(200, json.dumps({"size": file.stat().st_size}).encode())

        def log_message(self, *_) -> None:
            pass
    return ThreadingHTTPServer((address, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8124)
    parser.add_argument("--address")
    parser.add_argument("--folder", type=Path, default=ROOT / "runtime/workshop")
    parser.add_argument("--offer", type=Path, metavar="ZIP")
    parser.add_argument("--self-test", metavar="ADDRESS:PORT/CODE")
    args = parser.parse_args()
    if args.self_test:
        sys.exit(0 if self_test(args.self_test) else 1)
    if args.offer:
        put(args.folder, args.offer)
        return print("on offer:", offer(args.folder)["version"])
    if not args.address:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            args.address = probe.getsockname()[0]
    server, code = serve(args.folder, args.address, args.port), code_of(args.folder)
    print(f"type this on the Deck: {args.address}:{args.port}/{code[:4]}-{code[4:8]}-{code[8:]}\non offer: {offer(args.folder).get('version', 'nothing')}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
