"""The say/show stream: what is spoken, what is shown, and what happens when the model breaks the contract."""
import pytest

from deckotron.answer import AnswerParser, Mood, Say, Show, for_the_ear, two_sentences

GOOD = ("<say>Knapp zwei Stunden. Drossle auf vierzig Hertz.</say>"
        "<show>Etwa 1:40 h. Mit 40 Hz gut 2 h.</show><mood>amused</mood>")


def run(text, size=None):
    parser, out = AnswerParser(), []
    size = size or len(text) or 1
    for i in range(0, len(text), size):
        out += parser.feed(text[i:i + size])
    return out + parser.finish(), parser


def said(events):
    return [e.text for e in events if isinstance(e, Say)]


def shown(events):
    return [e.text for e in events if isinstance(e, Show)][-1:]


def test_wellformed_answer():
    events, parser = run(GOOD)
    assert said(events) == ["Knapp zwei Stunden.", "Drossle auf vierzig Hertz."]
    assert shown(events) == ["Etwa 1:40 h. Mit 40 Hz gut 2 h."]
    assert [e.mood for e in events if isinstance(e, Mood)] == ["amused"]
    assert parser.wellformed


@pytest.mark.parametrize("size", [1, 2, 3, 7, 11])
def test_chunk_boundaries_do_not_change_the_result(size):
    events, _ = run(GOOD, size)
    whole, _ = run(GOOD)
    assert (said(events), shown(events)) == (said(whole), shown(whole))


def test_first_sentence_is_available_before_the_answer_ends():
    parser = AnswerParser()
    assert said(parser.feed("<say>Knapp zwei Stunden. Dros")) == ["Knapp zwei Stunden."]


def test_show_grows_while_it_streams():
    parser = AnswerParser()
    first = shown(parser.feed("<say></say><show>Etwa eine"))
    second = shown(parser.feed(" Stunde.</show>"))
    assert first == ["Etwa eine"] and second == ["Etwa eine Stunde."]


def test_empty_say_means_silence():
    events, _ = run("<say></say><show>Nur Text.</show>")
    assert said(events) == [] and shown(events) == ["Nur Text."]


def test_no_tags_at_all_shows_two_sentences_and_says_nothing():
    events, parser = run("Das geht so. Erst links. Dann rechts.", 4)
    assert said(events) == [] and shown(events) == ["Das geht so. Erst links."]
    assert not parser.wellformed


def test_nothing_at_all_yields_nothing():
    assert run("")[0] == []


def test_unclosed_say_is_still_spoken():
    events, parser = run("<say>Halb fertig", 3)
    assert said(events) == ["Halb fertig"]
    assert not parser.wellformed


def test_say_without_show_puts_the_spoken_text_on_screen():
    assert shown(run("<say>Nur gesprochen.</say>")[0]) == ["Nur gesprochen."]


def test_missing_closing_say_before_show():
    events, _ = run("<say>Kurz und gut.<show>Kurz.</show>", 2)
    assert said(events) == ["Kurz und gut."] and shown(events) == ["Kurz."]


def test_text_outside_tags_is_never_spoken_or_shown():
    events, _ = run("Ich sehe nach.\n<say>Voll.</say> äh <show>100 %.</show> Ende", 5)
    assert said(events) == ["Voll."] and shown(events) == ["100 %."]


def test_foreign_tags_and_angle_brackets_are_not_swallowed():
    events, _ = run("<say>Klar.</say><show>FPS < 40, <b>mies</b>.</show>", 1)
    assert shown(events) == ["FPS < 40, <b>mies</b>."]


def test_uppercase_tags():
    assert said(run("<SAY>Ja.</SAY><SHOW>Ja.</SHOW>")[0]) == ["Ja."]


def test_second_answer_after_a_tool_call_replaces_the_bubble():
    events, _ = run("<say>Moment.</say><show>Ich sehe nach.</show><say>Voll.</say><show>100 %.</show>", 6)
    assert said(events) == ["Moment.", "Voll."] and shown(events) == ["100 %."]


def test_show_is_capped_at_two_sentences():
    assert shown(run("<show>Eins. Zwei. Drei.</show>")[0]) == ["Eins. Zwei."]


def test_unknown_mood_becomes_neutral():
    assert [e.mood for e in run("<show>x</show><mood>furious</mood>")[0] if isinstance(e, Mood)] == ["neutral"]


@pytest.mark.parametrize("text,want", [
    ("Etwa 3.5 Stunden, z. B. mit Pause. Danach laden. Ende.", "Etwa 3.5 Stunden, z. B. mit Pause. Danach laden."),
    ("Wirklich? Ja! Nein.", "Wirklich? Ja!"),
    ("Kein Punkt", "Kein Punkt"),
])
def test_two_sentences(text, want):
    assert two_sentences(text) == want


@pytest.mark.parametrize("text,want", [
    ("Mit 40 Hz läuft es.", "Mit 40 Hertz läuft es."),
    ("Noch 1:40 h.", "Noch eine Stunde 40."),
    ("Noch 2:05 h.", "Noch 2 Stunden 5."),
    ("Noch 3:00 h.", "Noch 3 Stunden."),
    ("Akku bei 58 %, 74 °C.", "Akku bei 58 Prozent, 74 Grad."),
    ("Es zieht 14,5 W.", "Es zieht 14 Komma 5 Watt."),
    ("Noch 20 GB frei.", "Noch 20 Gigabyte frei."),
    ("Nur 40 fps.", "Nur 40 Bilder pro Sekunde."),
    ("**Wichtig**: `ja`", "Wichtig: ja"),
    ("Um 18:30 Uhr.", "Um 18 Uhr 30."),
    ("Schon gut.", "Schon gut."),
    ("Der Code ist 4711.", "Der Code ist 4, 7, 1, 1."),
    ("The code: 0711", "The code: 0, 7, 1, 1"),
    ("4711.", "4, 7, 1, 1."),
    ("90210; you need me.", "9, 0, 2, 1, 0; you need me."),
    ("2077 Spieler.", "2077 Spieler."),
    ("Cyberpunk 2077 läuft.", "Cyberpunk 2077 läuft."),
    ("Noch 1 h 40 min.", "Noch eine Stunde 40."),
    ("52 min gespielt.", "52 Minuten gespielt."),
])
def test_for_the_ear(text, want):
    assert for_the_ear(text) == want


def test_english_names_are_written_the_way_the_german_voice_has_to_read_them():
    heard = for_the_ear("Laut ProtonDB läuft es, sagt Valve. LSFG-VK auf dem Steam Deck nicht.")
    assert not any(name in heard for name in ("ProtonDB", "Valve", "LSFG", "Steam")) and heard.startswith("Laut [[") and "läuft es, sagt [[" in heard
    assert for_the_ear("Upstream läuft.") == "Upstream läuft."
    assert for_the_ear("ProtonDB and Valve say so.", "en") == "ProtonDB and Valve say so."


@pytest.mark.parametrize("text,want", [
    ("1:40 h left at 40 Hz.", "one hour 40 left at 40 hertz."),
    ("2:00 h.", "2 hours."),
    ("58 %, 74 °C, 14.5 W.", "58 percent, 74 degrees, 14.5 watts."),
    ("21 GB, 40 FPS.", "21 gigabytes, 40 frames per second."),
])
def test_for_the_english_ear(text, want):
    assert for_the_ear(text, "en") == want


@pytest.mark.parametrize("text,want", [
    ("Der Code ist 4711 934172931bxyd. Ich vergesse nichts.", "Der Code ist 4, 7, 1, 1, 9, 3, 4, 1, 7, 2, 9, 3, 1, b, x, y, d. Ich vergesse nichts."),
    ("Notiert: 93147347912193.", "Notiert: 9, 3, 1, 4, 7, 3, 4, 7, 9, 1, 2, 1, 9, 3."),
    ("Der Code ist 12-A7.", "Der Code ist 1, 2, A, 7."),
    ("40Hz in Escape Simulator 2, der Code steht links.", "40 Hertz in Escape Simulator 2, der Code steht links."),
    ("Der Code steht auf dem Schild, 720p reicht, 1280x800 auch.", "Der Code steht auf dem Schild, 720p reicht, 1280x800 auch."),
    ("Die RTX4070 kostet viel.", "Die RTX4070 kostet viel."),
    ("Die Zusatzoption 1080p kostet 1500 Punkte.", "Die Zusatzoption 1080p kostet 1500 Punkte."),
])
def test_codes_are_read_out_whole_and_nothing_else_is(text, want):
    assert for_the_ear(text) == want
