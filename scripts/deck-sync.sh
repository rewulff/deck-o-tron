#!/bin/sh
# Copy the program to the Deck, for development. Everything else the Deck fetches itself, as it does for every user.
# Usage: scripts/deck-sync.sh [HOST]        (default: steamdeck)
# Side effects: replaces ~/.local/share/deck-o-tron/app/src and the start script on the Deck and marks the copy as one for development, so the
# plugin leaves it alone. The first time the Deck downloads about 1 GB. Starts nothing.
# Then on the Deck (or through ssh):  .local/share/deck-o-tron/app/deck-o-tron start|stop|status|log|set
# Or with the browser as the body:    ssh -L 8770:localhost:8770 HOST .local/share/deck-o-tron/app/deck-o-tron run
set -eu
cd "$(dirname "$0")/.."
host=${1:-steamdeck}
ssh -o BatchMode=yes "$host" 'mkdir -p ~/.local/share/deck-o-tron/app/runtime && rm -f ~/.local/share/deck-o-tron/app/VERSION'
rsync -a --delete --exclude __pycache__ src scripts/deck-o-tron "$host:.local/share/deck-o-tron/app/"
ssh -o BatchMode=yes "$host" .local/share/deck-o-tron/app/deck-o-tron setup
echo "synced to $host:.local/share/deck-o-tron/app"
