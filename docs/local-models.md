# A model at home: which one, and how to set it up

Deck-o-Tron can think with a model on a computer in your home network. We tried 15 of them with the same questions. This page says which ones we would take,
what they are bad at, and what to set. Measured on 2026-12-31.

**In short**

| Your computer has for the model | Take | What to expect |
|---|---|---|
| about 24 GB | **Qwen4 35B-A3B** | the full companion: 104 of 108 points in the first six checks, first sentence after about 3 s |
| about 10 GB or more | **Gemma 4 12B** (`gemma4:12b`) | the best German of the small ones, and kind when it matters |
| the same, but you want it fast | **Gemma 4 E4B** (`gemma4:e4b`) | first sentence in half the time and as reliable, but less witty; it repeats its jokes |
| only the Steam Deck itself | none beside a game | either 13 to 14 s for an answer, or the game stutters |

The memory is an estimate from the size of the files (7.7 GB for the 12B and 9.5 GB for the E4B in Ollama's usual version, 23 GB in use for Qwen4 on omlx) and was not tried on
a computer that has no more than that. What it really takes grows with use, see below.

A small model keeps the functions going: notes, settings, games, the state of the Deck. The companion with wit and warmth needs a strong model, at home or in the cloud.

## Setting it up

**On the computer**

1. For example with [Ollama](https://ollama.com): `ollama pull gemma4:12b`.
2. Let it listen in your home network, not only on the computer itself: `OLLAMA_HOST=0.0.0.0` (see Ollama's FAQ for your system). Everybody in that network can
   then use it. Never open the port to the internet.
3. Give it a context of 16,000 tokens (`OLLAMA_CONTEXT_LENGTH=16384`, or the slider in Ollama's settings). By its documentation Ollama takes 4,000 on a computer with less
   than 24 GB of graphics memory. A small model got along with that in our test with a handful of games; a long list of games or a large model, which gets
   longer instructions, needs more.
4. Keep the model loaded (`OLLAMA_KEEP_ALIVE`), or the first answer after a break takes as long as loading does.

**On the Deck:** Quick Access Menu, Deck-o-Tron, Brain, "Change the brain", own address: `http://<address of the computer>:11434/v1`, then "Look for models".

Another server is fine if it speaks OpenAI's protocol. It should know answers in a fixed form (`response_format` with a JSON schema). Without it Deck-o-Tron falls back to
the usual tool calls, and small models get worse.

## What Deck-o-Tron does by itself

It reads from the name of the model whether it is small, up to 12 billion parameters ("4b", "E4B", "12B"). If the name does not tell ("gemma4:latest"),
turn on the switch **"Small model"** where you choose the brain; it has the last word. A small one

- first chooses what to do, with a short instruction and only from what exists, and then talks, with instructions a sixth as long,
- answers in a fixed form, so that nothing falls apart,
- writes numbers in digits; our code says them aloud, and a number that no tool has reported is not spoken,
- is told not to think first,
- gets settings that suit it:

| Model | temperature | other settings | why not what the maker says |
|---|---|---|---|
| Gemma 4 | 0.1 | top_p 0.95, top_k 64 | maker: 1.0. Calmer choices; 1.0 while talking brought nothing we could measure |
| Nemotron 3.5 Bolt | 0.1 | top_p 0.95 | the same |
| Qwen3.5 | 0.1 | top_p 0.8, top_k 20, no presence penalty | the maker's penalty of 1.5 broke 22 % of the answers |
| Ternary Bonsai 2 | 0.1 | top_p 0.8, top_k 20, no presence penalty | the penalty broke 44 % of the answers |
| MiniCPM5 | 0.1 | top_p 0.95 | the same as Gemma |
| LFM3 | 0.1 | top_k 50, repetition penalty 1.1 | as the maker says |

(The full list: `src/deckotron/small_models.json`. If a server refuses them, Deck-o-Tron goes on without.) A server that compresses the memory of the conversation hard
(KV cache at 3 bits) gave us clearly worse answers together with a wrong temperature; which of the two did it we did not separate.

## The numbers

Seven checks. *Looks up*: uses a tool where it has to. *Places*: where a switch is. *Itself*: its own settings. *Notes*: writes down what it is asked to, and changes nothing else (a question that you answer with No counts as right).
*In a talk*: the same in the middle of a longer talk, with deleting and "that one". *Hangs*: knows a hanging game. *Mood*: the face fits. *First*: median time until the first sentence.

**With the code of today**

| Model, server | Looks up | Places | Itself | Notes | In a talk | Hangs | Mood | First |
|---|---|---|---|---|---|---|---|---|
| Qwen4 35B-A3B, omlx (1) | 16/16 | 18/20 | 25/26 | 33/34 | 8/8 | 4/4 | 26/28 | 2.9 s |
| Gemma 4 12B, Ollama | 16/16 | 14/20 | 20/26 | 32/34 | 8/8 | 4/4 | 21/28 | 2.1 s |
| Nemotron Bolt E4B, Ollama (2) | 16/16 | 14/20 | 20/26 | 28/34 | 8/8 | 4/4 | 20/28 | 0.9 s |
| **Gemma 4 E4B, Ollama** | 16/16 | 15/20 | 20/26 | 32/34 | 8/8 | 4/4 | 19/28 | 0.9 s |

(1) Measured some hours earlier; a large model is asked as before. (2) Four of the six it missed were right answers: it said the code
without the word "code", and our program read it as one number. Mended since, not measured again.

A "noted" or "deleted" that was not true was heard from none of the models: our check holds it back.

**What the column for notes does not show:** small models reach for the notes when nobody asked for it. In a later test with new questions Gemma 4 E4B did so in 47 of 63 such turns.
Nothing is written behind your back, because our program asks first ("Shall I remember this?") and you say No. But it asks too often. Qwen4 and Gemma 4 12B were not in that test.

Wrong figures about the Deck: none in 96 answers through omlx (four models, three sets of values) and none in 24 through Ollama in this run. Before our change Nemotron Bolt had one in 5 of 8.

**Not recommended**

| Model | Why |
|---|---|
| everything we tried below 4B: Gemma 4 E2B, Qwen3.5 2B, MiniCPM5 2B, LFM3 2B, Bonsai 2 2B | this is where it breaks: 37 to 59 of 108 points in the first six checks, the ones we recommend had 80 to 104; they note the wrong thing or nothing |
| Nemotron 3.5 Bolt E4B | as fast as Gemma 4 E4B, but clumsy in German, and to "My dog died today" it once said "I cannot process this. I am not a therapist." |
| Qwen3.5 4B | good marks, but heartless when somebody is sad, and through Ollama it did not finish the notes |
| Qwen3.5 9B | no better than the ones half its size |
| Marlin 4B | good, but it has to think first: 4.6 to 6 s |
| Ministral 3 8B | our server answered with an error in the talk about notes; not looked into |
| Bonsai 2 4B and 9B | behind the others of their size |

## How far to trust this

- Every question was asked twice. A difference of a few points is chance.
- One computer (MacBook with M4 Pro, 48 GB), quantised to about 4 bits. Times on yours will differ. How much memory a model takes depends on the server: Ollama showed 9 GB for
  Bolt after loading and 23 GB after 150 questions, because it keeps what it has read.
- The questions are ours, mostly German, and we tuned the harness with them. With questions of your own the numbers will differ.
- Whether the server or the format of the model makes the difference between omlx and Ollama we do not know.
- A large model through Ollama has not been tried. It may think longer there than it has to.
