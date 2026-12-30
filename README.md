<p align="center"><img src="docs/images/header.jpg" alt="Deck-o-Tron: two glowing eyes over toy robots at a campfire. Meet your new mate on the Deck." width="100%"></p>

# Deck-o-Tron

**Meet your new mate on the Deck.**

Deck-o-Tron itself is free. If you like it: [buy me a coffee](https://www.buymeacoffee.com/renewulff).

A voice companion for the Steam Deck. Two eyes float over the running game; hold a button, talk,
and get a short answer as a speech bubble and, when it matters, as a spoken sentence. The thinking
is done by the Claude Code CLI, so an existing Claude subscription is enough.

Unofficial, not affiliated with Anthropic or Valve.

## Why it exists

I built Deck-o-Tron mainly for myself: as a notepad and a hint giver for the outrageously brilliant
[Escape Simulator 2](https://store.steampowered.com/app/2879840/). Codes, lamp orders, "what was that symbol again?", all without putting the Deck down or
looking for a pen. The rest grew around it. If it helps you as well, all the better.

## What it can do

Hold the back button, say it in your own words, let go. English and German.

| | You say | It does |
|---|---|---|
| **Remember** | "Remember, the code is 4711." "What was the code?" "Forget that." | keeps notes for the running game and about you, without leaving the game |
| **Hints** | "I'm stuck." "What do I have to do here?" "What does it say there?" | looks at the game and gives a small hint first, the solution only if you ask for it |
| **A game that does not start** | "Why won't it start?" "It keeps crashing." | reads the error messages and what was updated since, asks ProtonDB, names the likely reason; can try the game once without its launch options, remove them and put them back |
| **Performance** | "Set it to 40 fps." "Limit it to 8 watts." "Undo that." | changes frame rate and power limit, only for the running game |
| **Games** | "Start Hades." "Close the game." | starts and closes installed games |
| **Find a setting** | "Where do I find night mode?" | shows the way and opens the page |
| **Battery and heat** | "How long will the battery last?" "How hot is it?" | answers from the real values; can speak up by itself when the battery is low, if you switch that on |
| **Storage** | "What takes up most space?" | names the biggest games and those not played for long, and opens the storage page; it deletes nothing |
| **Tour** | "Give me a tour." | shows all this in eleven short steps |

It has a character: a small megalomaniac with nine moods, from burning eyes to theatrical tears. When you are truly down, the jokes stop.

**You stay in charge.** Before it changes a setting or starts, closes or looks at a game, it asks, and only a pressed button is a Yes (looking can be set to "at once" or
"never"). A note is shown word for word and can be taken back with one button.

**In the menu:** voice (small and high, big and deep) and volume, place and color of the eyes, how long eyes and bubble stay, the talk button (also as a combination with View,
if the game needs the back buttons), battery alert, language, your notes, the limits of your Claude account, updates, sign-in and sign-out.

<p align="center"><img src="docs/images/talk.jpg" alt="Illustration, not a real game: eyes in the corner and a bubble with the question how much battery is left, and the answer" width="49%"> <img src="docs/images/ask.jpg" alt="Illustration, not a real game: the question whether to set the frame rate to 40, with L4 for Yes and R4 for No" width="49%"></p>

<p align="center"><img src="docs/images/moods.png" alt="Nine moods in six colors: amused, doubtful, alarmed, smug with flames, neutral, crying with tears, annoyed, kind, delighted" width="60%"></p>

## State

An early version by one person, so far used on one Steam Deck with SteamOS 3.10. It relies on parts of Steam that Valve does not document and
that an update can change. It can be wrong: it says so when it guesses, but not always. It needs the internet, and every question uses a little of
your Claude account.

## Install on a Steam Deck

Needs [Decky Loader](https://decky.xyz), an account that can use Claude Code, and about 2 GB on the internal storage. No Desktop Mode,
terminal or root.

1. Decky, gear, General: switch on Developer mode. Developer, "Install Plugin from ZIP File": `Deck-o-Tron.zip`.
2. Open Deck-o-Tron in the Quick Access Menu and press **Set up**. It downloads about 1 GB from the original sources, each file pinned by
   checksum. The menu may be closed meanwhile; an interrupted download goes on where it was.
3. Press **Install Claude Code** (Anthropic's own installer, unchanged) and **Sign in**.
4. Switch it on, hold the back button L5 and talk. The first time it shows itself in a short tour.

New versions show up in the Deck-o-Tron menu with a button; Decky asks before it installs one. Settings and downloads stay. **Sign out** in the menu signs Claude Code out on this Deck. Remove Deck-o-Tron in Decky's plugin list; the downloads are in
`~/.local/share/deck-o-tron` and can be deleted there.

## Privacy

- Your voice is recognised on the Deck and never stored or sent. The microphone runs only while the button is held.
- The recognised text and facts about the Deck, such as the names of installed games, go to Anthropic under your own account.
- A picture of the game goes to Anthropic only when you ask for help with the screen, by default after a question every time.
- Notes that you ask for ("remember …") stay in one file on the Deck and go to Anthropic along with what you say. The menu shows and deletes them.
- If you ask about trouble with a game, its number and your IP address go to ProtonDB and Valve.
- While its menu is open, the plugin asks GitHub for a new version, at most once a day. GitHub sees your IP address, nothing else is sent.
- Setup downloads from Hugging Face and PyPI, Claude Code comes from Anthropic. There is no server of ours and no telemetry of ours.

## Disclaimer

- **A hobby project, unofficial.** Not made, endorsed or supported by Anthropic, Valve or Pine Studio. Steam, Steam Deck, Claude, Escape Simulator and
  all other names belong to their owners and are used only to say what this works with.
- **An AI answers, and it can be wrong,** also about your game, your battery and the reason of an error. Read the question on the screen before you press Yes.
- **At your own risk.** With your Yes it changes performance settings and launch options, and starts and closes games. What was not saved in a game is lost when it is
  closed. There is no warranty, see the [MIT license](LICENSE).
- **Your account, your limits.** It uses your own Claude account; Anthropic's terms and prices apply to you.
- **Do not tell it secrets.** Notes are kept as plain text on the Deck, and what you say goes to Anthropic as text.

## Develop

On a computer with `uv` and Chrome, where facts about the Deck come from canned data:

```
uv sync
uv run deck-o-tron setup      # once: about 900 MB of models, voices and the speech program Piper into runtime/
uv run deck-o-tron            # then open http://localhost:8770, hold the space bar and talk
```

On a Deck, over SSH (`pnpm` is needed for the plugin):

```
scripts/deck-sync.sh          # the program; marked as a copy for development, which the plugin leaves alone
scripts/plugin-update.sh      # the installed plugin
scripts/build-plugin.sh       # runtime/plugin/Deck-o-Tron.zip
ssh steamdeck .local/share/deck-o-tron/app/deck-o-tron start      # also: stop, status, log, set position=left
```

Each question uses a little of the Claude subscription; `runtime/usage.json` counts it.

## Layout

```
docs/protocol.md         wire format between body and brain
THIRD_PARTY.md           what we use, what setup downloads, and the licences
src/deckotron/           brain; deck/ is the body on the Deck, body/ the browser page, locales/ has persona and strings
plugin/                  the Decky plugin
scripts/deck-sync.sh     copies the program to a Deck, for development
scripts/plugin-update.sh updates the installed Decky plugin and reloads it
scripts/build-plugin.sh  builds the Decky plugin with the program in it
scripts/guide.py         checks the guide to the Deck against Steam's own files
scripts/wheels.py        pins the Python packages for the Deck from uv.lock
```

## Tests

```
uv run pytest            # no network, no model
uv run pytest -m live    # starts the real claude process and checks that it has only our tool
```
