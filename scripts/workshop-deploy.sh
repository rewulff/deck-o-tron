#!/bin/sh
# Put the workshop program, and a version if one is named, on the machine that runs it, and test it from here.
# Usage: scripts/workshop-deploy.sh HOST ADDRESS:PORT [Deck-o-Tron-X.Y.Z.zip]
# Expects on HOST: /opt/deckotron-workshop writable for the user, and a service deckotron-workshop that this user may restart with sudo.
# Side effects: replaces our three files there, restarts that one service; a named version is on offer for every connected Deck at once. Records and the code stay.
# Shows the code at the end: it has to be typed on the Deck.
set -eu
cd "$(dirname "$0")/.."
host=$1; address=$2; zip=${3:-}
there=/opt/deckotron-workshop
ssh -o BatchMode=yes "$host" "mkdir -p $there/scripts $there/src/deckotron"
scp -qp scripts/workshop.py "$host:$there/scripts/"
scp -qp src/deckotron/__init__.py src/deckotron/workshop.py "$host:$there/src/deckotron/"
if [ -n "$zip" ]; then
  scp -qp "$zip" "$host:/tmp/"
  ssh -o BatchMode=yes "$host" "python3 $there/scripts/workshop.py --folder $there/data --offer /tmp/$(basename "$zip") && rm /tmp/$(basename "$zip")"
fi
ssh -o BatchMode=yes "$host" sudo -n /usr/bin/systemctl restart deckotron-workshop.service
sleep 2
code=$(ssh -o BatchMode=yes "$host" cat $there/data/code)
python3 scripts/workshop.py --self-test "$address/$code"
echo "type this on the Deck: $address/$code"
