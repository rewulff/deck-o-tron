"""Why a game does not start: facts from Steam's files, other people's knowledge, and what to try first."""
import time

import pytest

from deckotron import lookup
from deckotron.deck import trouble as t
from deckotron.deck_tools import game_trouble

NOW = 1_800_000_000


def stamp(ago):
    return time.strftime("[%Y-%m-%d %H:%M:%S]", time.localtime(NOW - ago))


@pytest.fixture
def home(tmp_path):
    steam = tmp_path / ".local/share/Steam"
    for folder in ("steamapps", "logs", "config"):
        (steam / folder).mkdir(parents=True)

    def game(appid, name, flags=4):
        (steam / f"steamapps/appmanifest_{appid}.acf").write_text(f'"appid" "{appid}"\n"name" "{name}"\n"StateFlags" "{flags}"')
    game(620, "Portal 2")
    (steam / "logs/gameprocess_log.txt").write_text("\n".join([
        f"{stamp(9000)} AppID 620 adding PID 1 as a tracked process \"game", f"{stamp(8990)} AppID 620 adding PID 2 as a tracked process",
        f"{stamp(1800)} Remove 620 from running list",
        f"{stamp(900)} AppID 10074614213990416384 adding PID 3 as a tracked process \"game", f"{stamp(890)} Remove -1949288384 from running list",
        f"{stamp(600)} AppID 620 adding PID 4 as a tracked process \"game", f"{stamp(595)} Remove 620 from running list"]))
    (steam / "logs/compat_log.txt").write_text('[x] Mapping AppID 620 to tool "proton-stable" with priority 85\n')
    (steam / "config/config.vdf").write_text('"CompatToolMapping" { "7" { "name" "proton_7" "config" "" } "620" { "name" "" } }')
    return tmp_path, steam, game


def test_the_last_starts_and_their_length(home):
    facts = t.facts(home[0], 620, NOW)
    assert facts["last_starts"] == [{"minutes_ago": 150, "ran": "120 min"}, {"minutes_ago": 10, "ran": "5 s"}] and facts["last_start_ended_within_a_minute"] is True
    assert facts["compatibility"] == {"tool": "proton-stable", "chosen_by_user": False} and facts["files"] == "complete"


def test_a_start_whose_end_was_never_noted_does_not_swallow_the_next(home):
    log = home[1] / "logs/gameprocess_log.txt"
    log.write_text(f'{stamp(90000)} AppID 620 adding PID 1 as a tracked process "game"\n{stamp(600)} AppID 620 adding PID 1 as a tracked process "game"\n'
                   f'{stamp(300)} Remove 620 from running list\n{stamp(60)} AppID 620 adding PID 9 as a tracked process "game"')
    facts = t.facts(home[0], 620, NOW, home[0])
    assert [s["ran"] for s in facts["last_starts"]] == ["unknown", "5 min", "unknown"] and not facts["last_start_ended_within_a_minute"]


def test_an_added_game_has_other_numbers_in_the_log(home):
    facts = t.facts(home[0], 2345678912, NOW)
    assert facts["steam_game"] is False and facts["last_starts"] == [{"minutes_ago": 15, "ran": "10 s"}]
    assert "game_check_files" not in [s.get("topic") for s in t.next_steps(facts, {})]


def test_without_a_name_it_is_the_game_started_last(home):
    assert game_trouble("", home[0], lambda appid: {"asked": appid})["game"] == "Portal 2"
    (home[1] / "logs/gameprocess_log.txt").write_text("")
    assert game_trouble("", home[0], None)["done"] is False
    assert "Portal 2" in game_trouble("Portal", home[0], None)["reason"]


@pytest.mark.parametrize("flags,files,first", [(4, "complete", "game_compatibility_tool"), (6, "an update is waiting", "current_downloads"),
                                               (1026, "being installed or updated now", "current_downloads"), (516, "an update is paused", "current_downloads"),
                                               (4 + 128, "missing or damaged", "game_check_files")])
def test_the_state_of_the_files_decides_what_comes_first(home, flags, files, first):
    home[2](620, "Portal 2", flags)
    facts = t.facts(home[0], 620, NOW)
    assert facts["files"] == files and t.next_steps(facts | {"free_gb_on_its_drive": 50}, {})[0]["topic"] == first


def test_a_chosen_proton_and_a_hopeless_game_are_said(home):
    (home[1] / "config/config.vdf").write_text('"CompatToolMapping" { "620" { "name" "proton_7" } }')
    facts = t.facts(home[0], 620, NOW)
    assert facts["compatibility"] == {"tool": "proton_7", "chosen_by_user": True}
    assert "by hand" in t.next_steps(facts, {})[0]["why"]
    assert any("others" in s["why"] for s in t.next_steps(facts, {"protondb": {"tier": "borked"}}))


def test_no_logs_no_claims(tmp_path):
    assert t.facts(tmp_path, 620, NOW) == {"steam_game": True}


PLAYERS = {"tier": "gold", "trendingTier": "silver", "total": 42, "score": 0.5}
TESTED = {"success": 1, "results": {"resolved_category": 2, "resolved_items": [
    {"display_type": 3, "loc_token": "#SteamDeckVerified_TestResult_InterfaceTextIsNotLegible"}, {"display_type": 4, "loc_token": "#x_TestResult_Fine"}]}}


def test_both_are_asked_with_the_number_of_the_game_and_nothing_else():
    asked = []

    def get(url):
        asked.append(url)
        return PLAYERS if "protondb" in url else TESTED
    assert lookup.ask(620, get) == {"protondb": {"tier": "gold", "recently": "silver", "reports": 42},
                                    "valve_deck_test": {"result": "playable, with some effort", "remarks": ["interface text is not legible"]}}
    assert sorted(asked) == ["https://store.steampowered.com/saleaction/ajaxgetdeckappcompatibilityreport?nAppID=620",
                             "https://www.protondb.com/api/v1/reports/summaries/620.json"]


@pytest.mark.parametrize("answer", [OSError("offline"), {}, [], {"results": []}])
def test_no_answer_is_said_and_harms_nothing(answer):
    def get(url):
        if isinstance(answer, Exception):
            raise answer
        return answer
    told = lookup.ask(620, get)
    assert told["protondb"] == {"result": "no answer"} and told["valve_deck_test"]["result"] in ("no answer", "not tested")


def test_an_added_game_is_never_looked_up(home):
    entry = b"\x00shortcuts\x00\x000\x00\x02appid\x00" + (2345678912).to_bytes(4, "little") + b"\x01AppName\x00Moonlighter\x00\x08\x08"
    file = home[1] / "userdata/7/config/shortcuts.vdf"
    file.parent.mkdir(parents=True)
    file.write_bytes(entry)

    def never(appid):
        raise AssertionError("asked the network")
    assert game_trouble("moonlighter", home[0], never)["game"] == "Moonlighter"


def said(ago, *texts):
    return "\n".join(f"{stamp(ago)} {text}" for text in texts) + "\n"


@pytest.fixture
def broken_addon(home):
    """What was seen on a Deck: an update of Lossless Scaling, after which every game with the add-on ended at once."""
    tmp_path, steam, game = home
    noise = ("Error: this is said by every start 7", "Adding process 5 for gameID 620")
    (steam / "logs/console-linux.txt").write_text(said(9000, *noise) + said(596, "Error: this is said by every start 9", noise[1],
        "lsfg-vk: An error occurred while trying to extract the shaders, exiting:", "- Shader not found: p_delta[9] (FP16).",
        "failed to read /home/deck/.cache/x for someone@example.com"))
    (steam / "userdata/7/config").mkdir(parents=True)
    (steam / "userdata/7/config/localconfig.vdf").write_text('"apps" { "62" { "LaunchOptions" "wrong" } "620" { "cloud" { "x" "}" } "LaunchOptions" "~/lsfg \\"a b\\" %command%" } }')
    (steam / "steamapps/appmanifest_993090.acf").write_text(f'"appid" "993090"\n"name" "Lossless Scaling"\n"LastUpdated" "{NOW - 5000}"')
    (steam / "steamapps/appmanifest_9.acf").write_text(f'"appid" "9"\n"name" "Another game"\n"LastUpdated" "{NOW - 5000}"')
    return home


def test_the_real_reason_is_read_from_the_log(broken_addon):
    facts = t.facts(broken_addon[0], 620, NOW)
    log = facts["log_of_the_last_start"]
    assert any("p_delta" in line for line in log) and not any("every start" in line or "Adding" in line for line in log)
    assert "lsfg-vk" in facts["cause_found_in_the_log"] and [u["name"] for u in facts["updated_since_then"]] == ["Lossless Scaling"]
    assert facts["launch_options"] == '~/lsfg "a b" %command%'
    steps = t.next_steps(facts, {})
    assert steps[0]["tool"] == "launch_options" and "game_check_files" not in [s.get("topic") for s in steps]


def test_what_goes_to_the_model_names_no_person(broken_addon):
    text = " ".join(t.facts(broken_addon[0], 620, NOW)["log_of_the_last_start"])
    assert "failed to read ~/.cache/x" in text and "deck" not in text and "example.com" not in text


def test_an_unknown_addon_is_still_the_first_suspect_and_files_the_last(home):
    facts = t.facts(home[0], 620, NOW) | {"launch_options": "mangohud %command%"}
    steps = t.next_steps(facts, {})
    assert steps[0]["action"] == "try_without" and "common reason" in steps[0]["why"] and steps[-1]["topic"] == "game_check_files"


@pytest.mark.parametrize("options,gone", [("%command% +password hunter2 +connect 1.2.3.4", "hunter2"), ('API_KEY="a b" %command%', "a b"), ("%command% -login max geheim", "max"),
                                          ("%command% --token=abc123", "abc123")])
def test_the_model_never_sees_a_password_in_launch_options(options, gone):
    assert gone not in t.harmless(options) and "%command%" in t.harmless(options)


def test_ordinary_launch_options_stay_readable():
    assert t.harmless("~/lsfg gamemoderun %command% -novid") == "~/lsfg gamemoderun %command% -novid"


@pytest.mark.parametrize("options,missing", [("~/lsfg %command%", "~/lsfg"), ("A=1 /opt/gone/x --fast %command%", "/opt/gone/x"), ("~/there %command%", ""),
                                             ("gamemoderun %command% -path /not/ours", ""), ("%command%", ""), ("", "")])
def test_a_starter_that_is_gone_is_found(tmp_path, options, missing):
    (tmp_path / "there").touch()
    assert t.missing_starter(tmp_path, options) == missing


def test_a_game_whose_starter_is_gone_needs_no_log_to_be_explained(home, monkeypatch):
    monkeypatch.setattr(t, "launch_options", lambda *_: "~/lsfg %command%")
    facts = t.facts(home[0], 620, NOW)
    step = t.next_steps(facts, {})[0]
    assert "~/lsfg" in facts["cause_found_in_the_log"] and (step["tool"], step["action"]) == ("launch_options", "try_without")
