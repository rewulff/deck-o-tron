#!/usr/bin/env python3
"""Build or check the guide to the Deck, src/deckotron/guide.json, against Steam's own interface.

Usage: guide.py check|build [--host steamdeck]     (HOST "local" reads ~/.local/share/Steam on this machine)
It reads three things of Steam, and writes nothing there: the names in both languages, the pages with what stands on each, and the
default shortcuts of the Steam button. `check` ends with 1 if a name, a page, a place or a shortcut is no longer true, for example after
an update of Steam. `build` takes the names anew and writes guide.json; read the difference before you commit it.

The pages are found in minified code by their structure. If Steam's build changes, this script fails loudly instead of guessing.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

GUIDE = Path(__file__).resolve().parent.parent / "src/deckotron/guide.json"
STEAM = ".local/share/Steam"
LANGUAGES = {"de-DE": "german", "en-US": "english"}


def fetch(host: str, command: str) -> str:
    argv = ["sh", "-c", command] if host == "local" else ["ssh", "-o", "BatchMode=yes", host, command]
    return subprocess.run(argv, capture_output=True, check=True, cwd=Path.home()).stdout.decode("utf-8", "replace")


def names(host: str, language: str) -> dict[str, str]:
    found = {}
    for part in ("steamui", "shared"):
        source = fetch(host, f"cat {STEAM}/steamui/localization/{part}_{language}-json.js")
        start = re.search(r"JSON\.parse\((['`])", source)
        raw = re.match(r"(?:\\.|[^\\%s])*" % start[1], source[start.end():], re.S)[0]
        raw = re.sub(r"\\x([0-9A-Fa-f]{2})", lambda m: chr(int(m[1], 16)), raw)
        found |= json.loads(re.sub(r"\\(['`\\])", r"\1", raw), strict=False)
    return found


class Interface:
    """Which names appear on which page, followed from component to component."""

    def __init__(self, source: str) -> None:
        self._source, self._functions = source, {}
        for m in re.finditer(r"function ([\w$]+)\(|(?<=[ ,;])([\w$]{2,6})=(?=(?:[\w$]+(?:\.\w+)?\()?(?:function\(|\([^()]*\)=>|\w+=>))", source):
            self._functions.setdefault(m[1] or m[2], []).append(m.start())
        self.pages = {}
        for name, component in re.findall(r"route:\w+\.Settings\.(\w+)\(\),(?:link:[^,]+,)?content:\(0,\w+\.jsx\)\(([\w$]+),", source):
            self.pages.setdefault(f"/settings/{name.lower()}", component)       # a second Security page belongs to the desktop
        for name, component in re.findall(r"route:\w+\.AppProperties\.(\w+)\(\),(?:link:[^,]+,)?content:\(0,\w+\.jsx\)\(([\w$]+),", source):
            self.pages.setdefault(f"/app/{{appid}}/properties/{name.lower()}", component)
        self.pages |= {f"menu:{name.lower()}": component for name, component in re.findall(
            r"key:\w+\.(Settings|Perf|Help),.{0,300}?panel:\(0,\w+\.jsx\)\(([\w$]+),", source)}

    def _body(self, name: str) -> str:
        places = self._functions.get(name, [])
        if len(places) != 1:
            return ""
        at = depth = 0
        start = places[0]
        declared = self._source.startswith("function", start)
        for m in re.finditer(r"[(){}]", self._source[start:start + 200_000]):
            depth += 1 if m[0] in "({" else -1
            if depth == 0 and (m[0] == "}" if declared else self._source[start + m.end()] in ",;"):
                at = m.end()
                break
        return self._source[start:start + at]

    def on(self, page: str) -> set[str]:
        waiting, seen, found = [(self.pages[page], 6)], set(), set()
        while waiting:
            name, depth = waiting.pop()
            if name in seen:
                continue
            seen.add(name)
            body = self._body(name)
            found |= set(re.findall(r"#(\w+)", body))
            if depth:
                waiting += [(child, depth - 1) for child in re.findall(r"\.jsxs?\)\(([\w$]+),", body)]
        return found


def stands_on(name: str, found: set[str]) -> bool:
    """Some names are put together while running, such as "…Verify_" and the kind of program."""
    return name in found or any(part.endswith("_") and name.startswith(part) for part in found)


def shortcuts(source: str) -> set[str]:
    """"button_x release SHOW_KEYBOARD" for everything the Steam button does together with another one."""
    path, last, found = [], "", set()
    for line in map(str.strip, source.splitlines()):
        words = re.findall(r'"([^"]*)"', line)
        if line == "{":
            path.append(last)
        elif line == "}":
            path.pop()
        elif len(words) == 1:
            last = words[0]
        elif len(words) == 2 and words[0] == "binding":
            where = [p for p in path if p not in ("inputs", "bindings", "activators")]
            found.add(f"{where[-2]} {where[-1]} {words[1].split()[1].strip(',')}")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("check", "build"))
    parser.add_argument("--host", default="steamdeck")
    args = parser.parse_args()
    guide = json.loads(GUIDE.read_text(encoding="utf-8"))
    texts = {locale: names(args.host, language) for locale, language in LANGUAGES.items()}
    script = f"{STEAM}/steamui"
    interface = Interface(fetch(args.host, f"cat $(grep -l 'Settings_Page_Power' {script}/chunk*.js)"))
    routes = fetch(args.host, f"grep -ohE '`(/media|/library)`|/downloads`' {script}/chunk*.js")
    chords = shortcuts(fetch(args.host, f"cat {STEAM}/controller_base/chord_neptune.vdf"))
    wrong, places = [], {}
    for topic, entry in guide.items():
        if "shortcut" in entry:
            wrong += [f"{topic}: the Steam button does not do {entry['shortcut']!r}"] if entry["shortcut"] not in chords else []
            continue
        for locale, known in texts.items():
            now = [known.get(key, "?").strip(" :.") for key in entry["names"]]
            if args.action == "build":
                entry[locale] = now
            elif now != entry.get(locale):
                wrong.append(f"{topic}: {entry.get(locale)} is now {now}")
        wrong += [f"{topic}: Steam does not know {key}" for key in entry["names"] if key not in texts["en-US"]]
        page, thing = entry.get("open", ""), entry["names"][-1]
        if page.startswith(("/settings/", "/app/", "menu:")):
            if page not in interface.pages:
                wrong.append(f"{topic}: there is no page {page}")
            elif len(entry["names"]) > 2 and not stands_on(thing, places.setdefault(page, interface.on(page))):
                wrong.append(f"{topic}: {thing} was not found on {page}")
        elif page and page.rsplit("/", 1)[-1] not in routes:
            wrong.append(f"{topic}: there is no page {page}")
    if args.action == "build" and not wrong:
        GUIDE.write_text("{\n" + ",\n".join(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in guide.items()) + "\n}\n", encoding="utf-8")
    print("\n".join(wrong) or f"{len(guide)} entries agree with Steam on {args.host}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
