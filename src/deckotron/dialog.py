"""Dialog state machine: pure rules, no I/O.

``handle(event)`` returns the effects the brain has to carry out. Every event carries the turn it
belongs to; anything that is not about the current turn is stale and ignored. A press always wins.
"""
import re
from dataclasses import dataclass
from enum import StrEnum

MIN_SPEECH_S = 0.3


class State(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ASKING = "asking"           # waits for Yes or No before something is changed


# Events ------------------------------------------------------------------
@dataclass(frozen=True)
class Press:
    turn: int


@dataclass(frozen=True)
class Release:
    turn: int
    seconds: float


@dataclass(frozen=True)
class Heard:
    turn: int
    text: str


@dataclass(frozen=True)
class SpeechReady:
    """The first synthesised audio of an answer is on its way to the body."""
    turn: int


@dataclass(frozen=True)
class AnswerDone:
    """The model has finished and all audio has been sent."""
    turn: int


@dataclass(frozen=True)
class Played:
    turn: int


@dataclass(frozen=True)
class Failed:
    turn: int
    hint: str


@dataclass(frozen=True)
class Question:
    """The user has to confirm something."""
    turn: int


@dataclass(frozen=True)
class Answered:
    """Yes, no, or no answer in time: the model goes on."""
    turn: int


# Effects -----------------------------------------------------------------
@dataclass(frozen=True)
class Enter:
    state: State
    turn: int


@dataclass(frozen=True)
class Transcribe:
    turn: int


@dataclass(frozen=True)
class Ask:
    turn: int
    text: str


@dataclass(frozen=True)
class Abort:
    """Stop recognition, model and synthesis of this turn."""
    turn: int


@dataclass(frozen=True)
class Hint:
    """A short localised message; ``code`` is a key of the locale file."""
    turn: int
    code: str


class Dialog:
    def __init__(self) -> None:
        self.state = State.IDLE
        self.turn = 0
        self._played = False

    def handle(self, event) -> list:
        if isinstance(event, Press):
            return self._press(event.turn)
        if event.turn != self.turn:
            return []
        match self.state, event:
            case State.LISTENING, Release(turn, seconds):
                if seconds < MIN_SPEECH_S:
                    return [Hint(turn, "too_short"), *self._enter(State.IDLE)]
                return [*self._enter(State.THINKING), Transcribe(turn)]
            case State.THINKING, Heard(turn, text):
                if not re.search(r"\w", text):
                    return [Hint(turn, "not_heard"), *self._enter(State.IDLE)]
                return [Ask(turn, text.strip())]
            case (State.THINKING | State.SPEAKING), SpeechReady():
                self._played = False
                return self._enter(State.SPEAKING)
            case State.THINKING, AnswerDone():
                return self._enter(State.IDLE)
            case State.SPEAKING, AnswerDone():
                self._answered = True
                return self._enter(State.IDLE) if self._played else []
            case State.SPEAKING, Played():
                self._played = True
                return self._enter(State.IDLE) if self._answered else []
            case (State.THINKING | State.SPEAKING), Question():
                return self._enter(State.ASKING)
            case State.ASKING, Answered():
                return self._enter(State.THINKING)
            case (State.LISTENING | State.THINKING | State.SPEAKING | State.ASKING), Failed(turn, hint):
                return [Hint(turn, hint), *self._enter(State.IDLE)]
        return []

    def _press(self, turn: int) -> list:
        if turn <= self.turn:
            return []
        busy = self.state in (State.THINKING, State.SPEAKING, State.ASKING)
        abort = [Abort(self.turn)] if busy else []
        self.turn, self._played, self._answered = turn, False, False
        return [*abort, *self._enter(State.LISTENING)]

    def _enter(self, state: State) -> list:
        if state is self.state:
            return []
        self.state = state
        return [Enter(state, self.turn)]
