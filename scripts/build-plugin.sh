#!/bin/sh
# Build the Decky plugin: plugin/dist and runtime/plugin/Deck-o-Tron.zip, ready for "Install Plugin from ZIP file".
# Side effects: installs the locked build tools into plugin/node_modules. Touches no Deck.
set -eu
cd "$(dirname "$0")/.."
(cd plugin && pnpm install --frozen-lockfile --silent && pnpm run --silent check && pnpm run --silent build)
out=runtime/plugin
folder=$(mktemp -d)
mkdir -p "$folder/Deck-o-Tron/dist" "$out"
cp plugin/plugin.json plugin/package.json plugin/main.py LICENSE THIRD_PARTY.md README.md "$folder/Deck-o-Tron/"
cp -R licenses "$folder/Deck-o-Tron/"
sed '/^\/\/# sourceMappingURL=/d' plugin/dist/index.js > "$folder/Deck-o-Tron/dist/index.js"      # the map is not shipped
# The program itself, which the plugin unpacks into the home directory. In dist, because that is the only folder our update script may write to.
mkdir "$folder/app"
rsync -a --exclude __pycache__ src "$folder/app/"
cp scripts/deck-o-tron LICENSE "$folder/app/"
version=$(sed -n 's/.*"version": "\(.*\)".*/\1/p' plugin/package.json)
printf '%s %s' "$version" "$(cd "$folder/app" && find . -type f | LC_ALL=C sort | xargs shasum -a 256 | shasum -a 256 | cut -c1-12)" > "$folder/app/VERSION"
(cd "$folder/app" && zip -qr ../Deck-o-Tron/dist/app.zip .)
(cd "$folder" && zip -qr plugin.zip Deck-o-Tron)
mv "$folder/plugin.zip" "$out/Deck-o-Tron.zip"
rm -r "$folder"
unzip -l "$out/Deck-o-Tron.zip" | tail -n +4
