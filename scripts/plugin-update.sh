#!/bin/sh
# Build the Decky plugin and update the installed one on the Deck, without root. For development.
# Usage: scripts/plugin-update.sh [HOST]        (default: steamdeck)
# Side effects: overwrites main.py, package.json, everything in dist and the texts in ~/homebrew/plugins/Deck-o-Tron, after a copy to
# ~/.local/share/deck-o-tron/plugin-before; puts the ZIP into ~/Downloads; then asks Decky to reload this one plugin, with the same
# call as "Reload" in Decky's plugin list. Brain and body keep running. The first installation, and a changed plugin.json, which
# belongs to root, need "Install Plugin from ZIP file" in Decky.
# The folder licenses is left out: only root can add a folder to the plugin. It comes with the ZIP.
# Back: copy the files from plugin-before to the plugin's folder and reload the plugin in Decky.
set -eu
cd "$(dirname "$0")/.."
host=${1:-steamdeck}
scripts/build-plugin.sh > /dev/null
new=$(mktemp -d)
version=$(sed -n 's/.*"version": "\(.*\)".*/\1/p' plugin/package.json)
unzip -q runtime/plugin/Deck-o-Tron.zip -d "$new"
scp -q runtime/plugin/Deck-o-Tron.zip "$host:Downloads/Deck-o-Tron.zip"
if ! ssh -o BatchMode=yes "$host" cat homebrew/plugins/Deck-o-Tron/plugin.json | cmp -s - "$new/Deck-o-Tron/plugin.json"; then
  echo "not installed yet, or plugin.json changed: install ~/Downloads/Deck-o-Tron.zip in Decky" >&2
  exit 1
fi
ssh -o BatchMode=yes "$host" 'mkdir -p ~/.local/share/deck-o-tron/plugin-before && cp -r ~/homebrew/plugins/Deck-o-Tron/. ~/.local/share/deck-o-tron/plugin-before/'
rsync -r --checksum --inplace --exclude plugin.json --exclude licenses "$new/Deck-o-Tron/" "$host:homebrew/plugins/Deck-o-Tron/"
rm -r "$new"
ssh -o BatchMode=yes "$host" 'PYTHONPATH=$(ls -d ~/.local/share/deck-o-tron/app/runtime/python/*/websockets | tail -1) python3 - '"$version" <<'P'
import json, sys, time, urllib.request
from websockets.sync.client import connect
tab = next(t for t in json.load(urllib.request.urlopen("http://localhost:8080/json", timeout=5)) if t["title"] == "SharedJSContext")
with connect(tab["webSocketDebuggerUrl"], max_size=None) as steam:
    def run(code):
        steam.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": code, "awaitPromise": True, "returnByValue": True}}))
        while (reply := json.loads(steam.recv(timeout=20))).get("id") != 1:
            pass
        if "exceptionDetails" in reply["result"]:
            raise SystemExit(f"Decky did not reload it: {reply['result']['exceptionDetails']}")
        return reply["result"]["result"].get("value")
    run("DeckyBackend.call('loader/reload_plugin', 'Deck-o-Tron')")
    for _ in range(20):
        time.sleep(1)
        now = json.loads(run("JSON.stringify(DeckyPluginLoader.plugins.filter(p => p.name === 'Deck-o-Tron').map(p => p.version))"))
        if now == sys.argv[1:]:
            print("Decky now runs", now[0])
            break
    else:
        raise SystemExit(f"Decky still runs {now}, expected {sys.argv[1]}")
P
