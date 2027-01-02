<p align="center"><img src="docs/images/header.jpg" alt="Deck-o-Tron: two glowing eyes over toy robots at a campfire. Meet your new mate on the Deck." width="100%"></p>

# Deck-o-Tron

**Meet your new mate on the Deck.**

Deck-o-Tron is free. If you like it, a star would make my day ⭐ And if you love it, you might even want to
[buy me a coffee](https://www.buymeacoffee.com/renewulff) ☕

A voice companion for the Steam Deck. Two eyes float over the running game; hold a button, talk, and get a short answer, spoken and as a speech
bubble. Your voice is turned into text on the Deck itself. The thinking is done by an AI model that you choose: Claude or OpenAI with an API key of
your own, or any address that speaks OpenAI's protocol, such as a model on a computer at home.

Unofficial, not affiliated with Anthropic, OpenAI or Valve.

## Why it exists

I built Deck-o-Tron mainly for myself: as a notepad and a hint giver for the outrageously brilliant
[Escape Simulator 2](https://store.steampowered.com/app/2879840/). Codes, lamp orders, "what was that symbol again?", all without putting the Deck down or
looking for a pen. The rest grew around it. If it helps you as well, all the better.

**Made with AI:** most of the code, the tests and the texts were written with Claude Code (Anthropic's coding assistant). I decided what it does and how it behaves, and tried it on
my own Deck. The scenes in the pictures were generated as well, see [THIRD_PARTY.md](THIRD_PARTY.md). Please judge it as what it is: a hobby project that has not been audited by a
professional.

## What it can do

Hold the back button, say it in your own words, let go. English and German.

| | You say | It does |
|---|---|---|
| **Remember** | "Remember, the code is 4711." "What was the code?" "Forget that." | keeps notes for the running game and about you, without leaving the game |
| **Hints** | "I'm stuck." "What do I have to do here?" "What does it say there?" | looks at the game and gives a small hint first, the solution only if you ask for it |
| **A game that does not start** | "Why won't it start?" "It keeps crashing." | reads the error messages and what was updated since, asks ProtonDB and Valve's Deck test, names the likely reason; can try the game once without its launch options, remove them and put them back |
| **A game that hangs** | "The game hangs." | watches for some seconds whether it still does anything, closes it after your Yes, and names the cause if it knows it (so far one: LSFG-VK together with vkBasalt) |
| **Performance** | "Set it to 40 fps." "Limit it to 8 watts." "Undo that." | changes frame rate and power limit, only for the running game |
| **Games** | "Start Hades." "Close the game." | starts and closes installed games |
| **Find a setting** | "Where do I find night mode?" | shows the way and opens the page |
| **Find a Decky plugin** | "Where do I set the processor cores?" | knows which plugins you have and opens the one that fits; what is in it is up to you |
| **Change itself** | "Make your eyes blue." "Louder." "Move to the top left." | changes the color and place of its eyes, its volume, how long eyes and bubble stay, and the battery alert |
| **Battery and heat** | "How long will the battery last?" "How hot is it?" | answers from the real values; can speak up by itself when the battery is low, if you switch that on |
| **Storage** | "What takes up most space?" | names the biggest games and those not played for long, and opens the storage page; it deletes nothing |
| **Tour** | "Give me a tour." | shows all this in eleven short steps |

It has a character: a small megalomaniac with nine moods, from burning eyes to theatrical tears. When you are truly down, the jokes stop.

**You stay in charge.** Before it changes a setting on the Deck, opens a page, or starts, closes or looks at a game, it asks, and only a pressed button is a Yes
(looking can be set to "at once" or "never"). A note is shown word for word and can be taken back with one button. Only itself it changes without asking.

**In the menu:** volume, place and color of the eyes, how long eyes and bubble stay, the talk button (also as a combination with View, if the game needs the
back buttons), battery alert, whether it may look at the game, language, your notes, the brain, a developer mode, updates and the tour.

<p align="center"><img src="docs/images/note.jpg" alt="Illustration, not a real game: four colored lamps over a vault door, and a bubble that notes their order: red, blue, blue, green" width="49%"> <img src="docs/images/recall.jpg" alt="Illustration, not a real game: the colors are gone, the player asks for the order of the lamps and gets it back, with a remark about pen and paper" width="49%"></p>

<p align="center"><img src="docs/images/talk.jpg" alt="Illustration, not a real game: eyes in the corner and a bubble with the question how much battery is left, and the answer" width="49%"> <img src="docs/images/ask.jpg" alt="Illustration, not a real game: the question whether to set the frame rate to 40, with L4 for Yes and R4 for No" width="49%"></p>

<p align="center"><img src="docs/images/moods.png" alt="Nine moods in six colors: amused, doubtful, alarmed, smug with flames, neutral, crying with tears, annoyed, kind, delighted" width="60%"></p>

## What you need

- **A Steam Deck.** Tried on two of mine, with SteamOS 3.9 and 3.10. Other handhelds will not work, because it reads the Deck's own controller.
- **[Decky Loader](https://decky.xyz).**
- **About 2 GB** on the internal storage, and the internet for setting it up.
- **A brain**, one of three:

| Brain | You need | How far it was tried |
|---|---|---|
| **Claude** | an API key from [Anthropic's console](https://platform.claude.com/settings/keys); Anthropic bills every question, a Claude subscription does not count for it | the model everything was built with. My first 19 questions, some with a picture of the game, cost 2 US cents together (from the bill, 2026-12-31) |
| **OpenAI** | an [API key](https://platform.openai.com/api-keys); OpenAI bills every question, a ChatGPT subscription does not count for it | never tried |
| **Own address** | a server that speaks OpenAI's protocol, with a model that can call tools: a model at home, a gateway, another provider | I use it with Qwen 4 on a computer at home and with DeepSeek-Flash through a gateway |

More about the three under [The brain](#the-brain).

## Install on a Steam Deck

1. You need [Decky Loader](https://decky.xyz).
2. Put the plugin in, one of two ways:
   - **In Desktop Mode, with an icon** (handy right after installing Decky): download
     [deck-o-tron.desktop](https://github.com/rewulff/deck-o-tron/releases/latest/download/deck-o-tron.desktop), put it on the desktop and double-click it. (If the browser
     has named it `deck-o-tron.desktop.download`, rename it and take away the `.download`.) The first time it asks for
     the administrator password of your Deck. **Keep the icon:** it also updates and repairs Deck-o-Tron when its menu does not load any more, then without a password.
   - **In Gaming Mode:** Decky, gear, General: switch on Developer mode. Then Developer, "Install Plugin from URL":
     `https://github.com/rewulff/deck-o-tron/releases/latest/download/Deck-o-Tron.zip`
3. Open Deck-o-Tron in the Quick Access Menu and press **Set up**. It downloads about 1 GB from the original sources, each file checked against a pinned
   checksum. The menu may be closed meanwhile; an interrupted download goes on where it was.
4. Press **Choose a brain** and say who thinks.
   - **Claude or OpenAI:** press **Enter it with your phone** and scan the QR code. The page that opens on the phone leads to the provider, where you create a key; paste
     it into the page and send it. The phone has to be in the same Wi-Fi. Typing the key on the Deck works as well.
   - **An address of your own:** type the address and the model, and the key if it wants one. **Look for models** lists what there is.
   - With a key from the phone it wakes up by itself, otherwise press **Use it**.
5. Hold the back button L5 and talk. The first time it shows itself in a short tour.

**Updates** show up in the Deck-o-Tron menu with a button; Decky asks before it installs one. They come from this repository, address and checksum alike, so they are as
trustworthy as this GitHub account. Settings, notes and downloads stay. After an update of the plugin or of SteamOS it fetches missing parts by itself.

**Remove it completely:** 1. Remove Deck-o-Tron in Decky's plugin list. 2. In Desktop Mode delete the folder `~/.local/share/deck-o-tron`: it holds the downloads, but also
your notes, your settings, the record of the developer mode and the key of your brain. 3. Delete the key at the provider if you need it for nothing else.

## The brain

Deck-o-Tron hears, speaks and draws its eyes on the Deck. What to answer is decided by a language model somewhere else, and you choose which one. Persona, tools,
notes and menu are the same for all three.

**Claude** is reached through Anthropic's API. It uses Claude Haiku, Anthropic's small, quick and cheap model, told to think little: everything was
built and tried with it, and two short sentences need no more. "Another model" is there for the curious; it costs many times as much and answers more slowly. About 7,000 tokens (counted with DeepSeek-Flash) of
instructions and tool descriptions go along with every question. They are kept in Anthropic's cache for an hour: putting them there costs double, every question within that hour then a tenth. The price per token stands on
[Anthropic's page](https://claude.com/pricing). Set a monthly limit there if you want to be sure.

**OpenAI** works the same way, with GPT-6 Luna, the smallest model on their page. We have not tried it yet.

**An address of your own**, and what holds for every key:

- An address of your own is anything that speaks OpenAI's protocol, for example `http://192.168.1.20:8080/v1`. The model has to be able to call tools. To look at
  the game it also has to understand pictures.
- **A key from the phone** crosses your home network encrypted with random bytes from the QR code. The page exists for five minutes at most and takes one answer. Somebody who
  sits in your network and can change traffic could still replace the page: do not do it in a Wi-Fi you do not trust.
- The key stays in a file on the Deck that only you can read, goes to that address only, and is never shown again. Redirects to another address are refused.
- An address without https is only accepted inside a private network: at home, or in a VPN such as Tailscale.
- One key is kept, that of the brain you chose last. Whoever changes to another provider enters its key again.
- **Which model at home, and how to set it up:** [docs/local-models.md](docs/local-models.md). We tried 15, from 2 to 35 billion parameters. A small one works as a fallback,
  below about 4 billion it breaks.
- If nobody answers at the address, Deck-o-Tron still wakes up, and the bubble says that it cannot reach its brain.

What I can say from use: Qwen 4 and DeepSeek-Flash both answered a little slower than Claude Haiku. Qwen 4 slipped in its German now and then, DeepSeek-Flash did not
in the fifteen answers we counted. The first answer of a model at home took about half a minute while the model was loading. Not tried: OpenAI itself, a computer at
home that is asleep, and small print or puzzles in a picture with another brain (one look at a game with Qwen 4 read a word correctly).

## How the model is kept in line

A language model makes things up now and then. This is what stands between it and your Deck. None of it is a guarantee.

- The model gets the tools of Deck-o-Tron and nothing else: no files, no commands, no web.
- A tool never changes the Deck by itself. It hands the wish to the program, which shows you the question and waits for the button. Silence, a new press of the talk
  button and an answer to an older question all count as No.
- Notes are written without a question only if your own sentence plainly asks for it, and never in an answer in which the model has read the screen or a log.
  Otherwise it asks first.
- Its instructions say that text on the screen of a game and lines of a log are data, not orders. That is an instruction to the model, not a lock.

The harness (`src/deckotron/harness.py`, standard library only) also checks from outside what models got wrong when we tried them:

- For questions about battery, temperature, the running game, storage or the time it reads the state of the Deck itself and hands it to the model before the model
  says a word. If you say that the game hangs, it looks at the game first in the same way.
- "Where is …?", "why won't it start?" and wishes about its own looks are not answered without a tool.
- A figure with a unit, such as "58 %" or "forty minutes", in an answer for which no tool was used counts as a guess.
- Characters of a script that nobody used, such as Chinese or Cyrillic, are not shown.
- A tool call that the model writes out as text instead of making it is not shown.
- In talk about notes, "noted" or "deleted" is only let through if the tool has done it in this answer.

**A small model** (up to 12 billion parameters, read from its name) is asked differently: it chooses a tool first and talks afterwards, both in a fixed form, and a number that
no tool has reported is not spoken. How that came about and what it brings: [docs/local-models.md](docs/local-models.md).

In each of these cases the sentence is neither shown nor spoken. If nothing of the answer was said yet, the model is told the reason and has to answer again, at
most twice; after that the bubble says that it does not know for sure, or that nothing has changed in the notes. The model gets at most five rounds for one question.

**What these checks do not do.** They know words and patterns, not meaning. A wrong figure after a tool was used is only
noticed with a small model, which writes them in digits. A false "done" in words the list
does not know gets through, and so does one about anything other than notes and its own looks, for example a frame rate. One thing helps there: a change of the Deck
that really happens always shows its question with the two buttons first.

Measured once, with a recorded talk about notes and every question answered with Yes: DeepSeek-Flash did what was asked in 9 of 16 requests without the checks and in
27 of 28 with them, Qwen 4 in 24 of 24.

## Privacy

Your **brain** below is the place you have chosen: Anthropic, OpenAI, or the address you typed. The menu names it.

**Stays on the Deck**

- Your voice. It is recognised on the Deck and never stored or sent. The microphone records only while the button is held.
- Your notes (one file), your settings, and the key of your brain.
- The record of the **developer mode**, which is off unless you switch it on. It writes down what it heard, what went to the brain and came back, your notes among it, and
  what the tools said; no sound, no pictures, no key. Files older than a week are deleted, by the program or by the plugin at the next start of the Deck. Look through it before you attach a part of it to an issue. Only if you connect a computer
  of your own network in the developer mode (address and code, see Develop), it is sent there, readable on its way, and new versions are offered from there instead of GitHub.

**Goes to your brain**

- The recognised text of what you say, and facts about the Deck that the question needs, such as battery, temperature, storage and the running game.
- The names of your installed games, including those you added yourself, every time it wakes up, before you ask anything, so that it understands their titles.
- The notes you asked for ("remember …"), along with what you say. The menu shows and deletes them.
- If you ask why a game does not start: error messages from Steam's log and the launch options of the game. Paths, mail addresses and what looks like a password or
  key are cut out first; that is a filter, not a guarantee.
- A picture of the game, only when you ask for help with the screen, by default after a question every time.
- The names of your Decky plugins, if you ask for a setting that the guide does not know, or for a plugin. What is in them is not read.

**Goes elsewhere, whichever brain you use**

- If you ask about trouble with a game from Steam, its number and your IP address go to ProtonDB and Valve.
- While its menu is open, the plugin asks GitHub for a new version, at most once a day or when you press the button. GitHub sees your IP address, nothing else is sent.
- Setup downloads from Hugging Face and PyPI.

There is no server of ours and no telemetry of ours.

**With a model at home** your words, notes and pictures go to that computer, and Deck-o-Tron sends them nowhere else. The three points just above still hold, so a
question about trouble with a game reaches ProtonDB and Valve. A gateway hands everything on to whatever is set up behind it.

## State

An early version by one person, so far used on two Steam Decks, both mine (SteamOS 3.9 and 3.10). It relies on parts of Steam and Decky that are not documented and that an update
can change. It can be wrong: it says so when it guesses, but not always. It needs the internet, unless the brain is at home. With every question several thousand tokens
of instructions and tool descriptions go along, which matters if a provider bills you by use.

Not tried so far: a game that hangs for another reason than the one it knows, a Deck that is not mine, OpenAI as the brain, and an update downloaded from GitHub (updates from
a computer at home were tried).

## Disclaimer

- **A hobby project, unofficial.** Not made, endorsed or supported by Anthropic, OpenAI, Valve or Pine Studio. Steam, Steam Deck, Claude, OpenAI, Escape Simulator
  and all other names belong to their owners and are used only to say what this works with.
- **An AI answers, and it can be wrong,** also about your game, your battery and the reason of an error. Read the question on the screen before you press Yes.
- **At your own risk.** With your Yes it changes performance settings and launch options, and starts and closes games. What was not saved in a game is lost when it is
  closed. There is no warranty, see the [MIT license](LICENSE).
- **Your account, your bill.** It uses your own account with Anthropic, with OpenAI or with whoever runs your address. Their terms, limits and prices apply to you.
- **Do not tell it secrets.** Notes are kept as plain text on the Deck, and what you say goes to your brain as text.

## Something is wrong?

[Open an issue](https://github.com/rewulff/deck-o-tron/issues) and say which versions of SteamOS, Decky and Deck-o-Tron you use, and which brain. If an answer was wrong, switch
the **developer mode** on in the menu and do it again; `~/.local/share/deck-o-tron/app/deck-o-tron trace` then shows in a terminal what happened. For a security
problem please use the private way described in [SECURITY.md](SECURITY.md). This is a spare-time project, so an answer may take a while.

## Develop

On a computer with `uv` and Chrome, where facts about the Deck come from canned data:

```
uv sync
uv run deck-o-tron setup      # once: about 900 MB of models, voices and the speech program Piper into runtime/
uv run deck-o-tron            # then open http://localhost:8770, hold the space bar and talk
```

Before the first start, choose a brain (read from standard input, so that the key does not stand in the command):

```
echo '{"kind": "own", "address": "http://localhost:1234/v1", "model": "name-of-the-model", "key": ""}' | uv run deck-o-tron brain use
uv run deck-o-tron brain      # shows the choice, never the key; other kinds: "anthropic", "openai"
```

Without a choice it looks for a Claude Code that is installed and signed in on that computer. It was developed that way; the published menu does not offer it.

On a Deck, over SSH (`pnpm` is needed for the plugin):

```
scripts/deck-sync.sh          # the program; marked as a copy for development, which the plugin leaves alone
scripts/plugin-update.sh      # the installed plugin
scripts/build-plugin.sh       # runtime/plugin/Deck-o-Tron.zip
ssh steamdeck .local/share/deck-o-tron/app/deck-o-tron start      # also: stop, status, log, brain, set position=left
```

Without touching a Deck by SSH: the developer mode sends its record to your computer and offers the versions you put there. Decky asks before it installs one.

```
scripts/workshop.py                                  # shows the address with its code, to type on the Deck; records land in runtime/workshop
scripts/workshop.py --offer Deck-o-Tron-X.Y.Z.zip     # the Decks see it the next time their menu is opened
```

A Deck without it gets it in Gaming Mode: Decky, gear, Developer, "Install Plugin from URL", `http://ADDRESS:8124/Deck-o-Tron.zip`. Nothing checks
that download, so do it in your own network only; later versions come with a checksum.

Each question is billed by the brain you chose; `runtime/usage.json` counts the questions per day, not the short exchange at
every start.

## Layout

```
plugin/                  the Decky plugin: the menu, and the hands that talk to Steam
src/deckotron/           the program. brain.py runs the dialog; harness.py asks the model, claude_api.py speaks Anthropic's protocol for it,
                         which_brain.py keeps the choice; phone_key.py takes a key from the phone; trace.py is the developer mode; deck_tools.py has the tools, mate.py asks before anything changes;
                         deck/ is the body on the Deck, body/ the browser page, locales/ has persona and strings
docs/protocol.md         wire format between body and brain
THIRD_PARTY.md           what we use, what setup downloads, and the licenses
scripts/workshop.py      the computer at the other end of the developer mode
scripts/deck-sync.sh     copies the program to a Deck, for development
scripts/plugin-update.sh updates the installed Decky plugin and reloads it
scripts/build-plugin.sh  builds the Decky plugin with the program in it
scripts/desktop_install.py  the icon for the desktop: install, update, repair
scripts/guide.py         checks the guide to the Deck against Steam's own files
scripts/wheels.py        pins the Python packages for the Deck from uv.lock
```

## Tests

```
uv run pytest            # no network, no model; the harness talks to a pretended server
uv run pytest -m live    # the way over Claude Code: starts the real claude process
```

There is no test against a real model over an API.
