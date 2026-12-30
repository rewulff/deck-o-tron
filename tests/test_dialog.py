"""The dialog rules: half duplex, a press always wins, nothing stale ever reaches the user."""
import pytest

from deckotron import dialog as d
from deckotron.dialog import Dialog, State


def drive(dialog, *events):
    out = []
    for event in events:
        out = dialog.handle(event)
    return out


def thinking(turn=1):
    dialog = Dialog()
    drive(dialog, d.Press(turn), d.Release(turn, 1.5), d.Heard(turn, "Hallo"))
    return dialog


def speaking(turn=1):
    dialog = thinking(turn)
    drive(dialog, d.SpeechReady(turn))
    return dialog


def test_a_full_spoken_turn():
    dialog = Dialog()
    assert dialog.state is State.IDLE
    dialog.handle(d.Press(1))
    assert dialog.state is State.LISTENING
    assert d.Transcribe(1) in dialog.handle(d.Release(1, 1.5))
    assert dialog.state is State.THINKING
    assert d.Ask(1, "Hallo") in dialog.handle(d.Heard(1, "Hallo"))
    dialog.handle(d.SpeechReady(1))
    assert dialog.state is State.SPEAKING
    dialog.handle(d.AnswerDone(1))
    assert dialog.state is State.SPEAKING
    dialog.handle(d.Played(1))
    assert dialog.state is State.IDLE


def test_a_silent_answer_ends_with_the_answer():
    dialog = thinking()
    dialog.handle(d.AnswerDone(1))
    assert dialog.state is State.IDLE


def test_played_before_the_answer_is_complete_does_not_end_the_turn():
    dialog = speaking()
    dialog.handle(d.Played(1))
    assert dialog.state is not State.IDLE
    dialog.handle(d.AnswerDone(1))
    assert dialog.state is State.IDLE


@pytest.mark.parametrize("make", [thinking, speaking])
def test_a_press_interrupts_and_listens(make):
    dialog = make(1)
    assert d.Abort(1) in dialog.handle(d.Press(2))
    assert dialog.state is State.LISTENING and dialog.turn == 2


def test_a_press_from_idle_aborts_nothing():
    assert not any(isinstance(e, d.Abort) for e in Dialog().handle(d.Press(1)))


def test_late_events_of_an_interrupted_turn_change_nothing():
    dialog = thinking(1)
    dialog.handle(d.Press(2))
    for late in (d.Heard(1, "alt"), d.SpeechReady(1), d.AnswerDone(1), d.Played(1), d.Release(1, 2.0), d.Failed(1, "brain")):
        assert dialog.handle(late) == []
        assert dialog.state is State.LISTENING


def test_a_replayed_or_older_press_is_ignored():
    dialog = thinking(5)
    assert drive(dialog, d.Press(5)) == [] and drive(dialog, d.Press(4)) == []
    assert dialog.state is State.THINKING


def test_a_tap_is_not_a_question():
    dialog = Dialog()
    dialog.handle(d.Press(1))
    out = dialog.handle(d.Release(1, 0.1))
    assert d.Hint(1, "too_short") in out and dialog.state is State.IDLE
    assert not any(isinstance(e, d.Transcribe) for e in out)


@pytest.mark.parametrize("text", ["", "  ", "."])
def test_silence_is_never_sent_to_the_model(text):
    dialog = Dialog()
    out = drive(dialog, d.Press(1), d.Release(1, 2.0), d.Heard(1, text))
    assert d.Hint(1, "not_heard") in out and dialog.state is State.IDLE
    assert not any(isinstance(e, d.Ask) for e in out)


def test_a_failure_returns_to_idle_with_a_hint():
    dialog = thinking()
    assert d.Hint(1, "brain") in dialog.handle(d.Failed(1, "brain"))
    assert dialog.state is State.IDLE


def test_the_body_learns_every_state_change():
    dialog, seen = Dialog(), []
    for event in (d.Press(1), d.Release(1, 1.0), d.Heard(1, "Hi"), d.SpeechReady(1), d.AnswerDone(1), d.Played(1)):
        seen += [e.state for e in dialog.handle(event) if isinstance(e, d.Enter)]
    assert seen == [State.LISTENING, State.THINKING, State.SPEAKING, State.IDLE]


def test_a_question_waits_for_its_answer_and_a_press_ends_it():
    dialog = thinking()
    assert dialog.handle(d.Question(1)) == [d.Enter(State.ASKING, 1)]
    assert dialog.handle(d.Played(1)) == [] and dialog.handle(d.SpeechReady(1)) == []       # "Shall I?" is being spoken
    assert dialog.handle(d.Answered(1)) == [d.Enter(State.THINKING, 1)]
    dialog.handle(d.Question(1))
    assert d.Abort(1) in dialog.handle(d.Press(2)) and dialog.handle(d.Answered(1)) == []
