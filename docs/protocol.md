# Body–brain protocol, version 1

One WebSocket, `ws://<brain>/ws`. The body connects; the brain listens on loopback only. Browsers may connect only from the brain's own page (Origin check). One body at a time: a new one replaces the old one, which is closed with code 4001 and must not reconnect.

Text frames are JSON objects with a `type`. Unknown fields are ignored. **Turns:** the body numbers its presses, starting above 0 and always increasing within a connection. Everything about a turn carries its number; both sides ignore messages about a turn that is no longer current.

**Audio**, both directions: binary frame of a little-endian uint32 turn number followed by mono PCM16. Microphone audio is 16 kHz; the rate of speech audio is announced in `speech`.

## Body to brain

| type | fields | meaning |
|---|---|---|
| `hello` | `v`, `body` | first message, within 5 s; a wrong version is refused with code 1002 |
| `press` | `turn` | key down: stop everything and listen |
| audio | | microphone, only between `press` and `release`; the brain keeps at most 30 s |
| `release` | `turn` | key up, after the last audio frame |
| `played` | `turn` | all audio up to `speech_end` has been heard |
| `confirm` | `turn`, `id`, `yes` | the button pressed after the `ask` with this `id`; only a pressed Yes counts as consent, and only for that question |
| `settings` | `name`, `value` | change one setting, ids from `options`; stops the current turn. Answered with `busy`, then `welcome`; unknown ids change nothing |

## Brain to body

| type | fields | meaning |
|---|---|---|
| `welcome` | `v`, `ui`, `locale`, `settings`, `options` | connected, or settings applied: localised strings, the current choice, and what can be chosen (`options.language`, `position`, `color` and so on, each a list of `id` and `name`) |
| `busy` | | switching settings; a new language takes a few seconds |
| `settings` | `settings` | changed by voice in the middle of an answer: the whole choice. Take over place, colour and times, and go on |
| `state` | `turn`, `state` | `idle`, `listening`, `thinking`, `speaking`, `asking` |
| `heard` | `turn`, `text` | what recognition understood |
| `tool` | `turn`, `name` | the model is using a tool |
| `look` | `turn` | a picture of the game is taken now: show it. The sign stays until the next `state` |
| `show` | `turn`, `text`, `stays` | the whole bubble text so far, replaces the previous one. `stays`, if there: seconds it has to stay readable at least, for steps to follow |
| `ask` | `turn`, `id`, `text`, `yes`, `no`, `seconds` | something would be changed: show the question with both answers. No answer in time, a new press or a lost connection mean No |
| `offer` | `turn`, `id`, `label` | something was done that the bubble shows: the No button takes it back while the bubble stands. Answered with `confirm`, `yes` false; without an answer it stays done |
| `mood` | `turn`, `mood` | `neutral`, `amused`, `doubtful`, `alarmed`, `smug`, `annoyed`, `kind`, `delighted`, `crying`; unknown ones look neutral |
| `speech` | `turn`, `rate` | speech audio follows |
| audio | | speech |
| `speech_end` | `turn` | no more speech audio in this turn |
| `hint` | `turn`, `text` | localised message instead of an answer, that the voice failed, or something said unasked, such as a low battery |
| `done` | `turn`, `raw`, `tools`, `timings` | unfiltered answer for the panel; milliseconds since `release` |

The choice is kept in `settings.json` of the brain's runtime folder. The brain follows changes to that file within a second and sends `busy` and
`welcome`, so the command line (`deck-o-tron set position=left`) and the Decky plugin need no connection of their own.
