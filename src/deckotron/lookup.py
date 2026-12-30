"""What others know about a game on the Deck: ProtonDB (reports by players) and Valve's own Deck test.

The only place in Deck-o-Tron that asks anybody on the network by itself. It is called only when the user asks about trouble with a game,
goes to exactly these two addresses, and sends the number of the game and nothing else about the Deck or the user.
"""
import json
import logging
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)

PROTONDB = "https://www.protondb.com/api/v1/reports/summaries/{}.json"
VALVE = "https://store.steampowered.com/saleaction/ajaxgetdeckappcompatibilityreport?nAppID={}"
CATEGORIES = {1: "unsupported on the Deck", 2: "playable, with some effort", 3: "verified: works well"}
PASSED = 4


def fetch(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "Deck-o-Tron"})
    with urllib.request.urlopen(request, timeout=5) as answer:
        return json.loads(answer.read(200_000))


def protondb(told: dict) -> dict:
    return {"tier": told["tier"], "recently": told.get("trendingTier"), "reports": told["total"]}


def valve(told: dict) -> dict:
    results = told["results"]
    if not isinstance(results, dict):
        return {"result": "not tested"}
    remarks = [re.sub(r"(?<=[a-z])(?=[A-Z])", " ", item["loc_token"].rpartition("TestResult_")[2]).replace("_", ": ").lower()
               for item in results.get("resolved_items") or [] if item.get("display_type") != PASSED]
    return {"result": CATEGORIES.get(results.get("resolved_category"), "not tested")} | ({"remarks": remarks[:5]} if remarks else {})


def ask(appid: int, get=fetch) -> dict:
    """Both answers; what cannot be reached or read says so."""
    def one(url, read):
        try:
            return read(get(url.format(int(appid))))
        except Exception as exc:                # no network, no entry, or a changed format: the rest still helps
            log.info("lookup: %r", exc)
            return {"result": "no answer"}
    with ThreadPoolExecutor(2) as pool:
        players, tested = pool.submit(one, PROTONDB, protondb), pool.submit(one, VALVE, valve)
        return {"protondb": players.result(), "valve_deck_test": tested.result()}
