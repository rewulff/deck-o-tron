# Third-party parts

Deck-o-Tron itself is licensed under MIT (`LICENSE`). This repository contains no third-party code, models or voices, and a few pictures made with other people's tools, see the end; the built Decky plugin contains three small parts, see below. Unofficial project, not affiliated with Anthropic, OpenAI or Valve. Checked on 2026-12-31.

## Downloaded by the user with `deck-o-tron setup`

Each file is pinned by version and SHA-256 in `src/deckotron/setup.py` and fetched from its original source, unchanged.

| Part | Version | Licence | Source |
|---|---|---|---|
| Piper (`piper-tts`), contains espeak-ng | 1.9.2, released 2026-12-15 | GPL-3.0-or-later, texts included in the download | https://github.com/OHF-voice/piper1-gpl, wheel from PyPI |
| Parakeet Ultra, GGUF Q8 | revision 39eeb55 | CC-BY-4.0: by moondream, converted by handy-computer | https://huggingface.co/handy-computer/parakeet-ultra-gguf |
| Voice Thorsten (medium) | revision b35e8d7 | dataset CC0, voice collection MIT | https://huggingface.co/rhasspy/piper-voices |
| Voice Joe (medium) | revision b35e8d7 | dataset CC0, voice collection MIT | https://huggingface.co/rhasspy/piper-voices |

## Python dependencies

Versions in `uv.lock`. Not part of this repository or the plugin: on a Deck `setup` fetches them from PyPI, pinned in
`src/deckotron/wheels.json`; elsewhere uv installs them.

| Package | Licence | Why |
|---|---|---|
| websockets | BSD-3-Clause | connection between body and brain |
| numpy | BSD-3-Clause and others | audio |
| transcribe-cpp, transcribe-cpp-native | MIT | speech recognition, and its compiled part |
| onnxruntime | MIT | runs Piper's voices |
| pathvalidate | MIT | needed by Piper, which runs as a program of its own |
| protobuf, flatbuffers, packaging | BSD-3-Clause; Apache-2.0; Apache-2.0 or BSD-2-Clause | needed by onnxruntime |

## In the Decky plugin

The built plugin contains the small connection code of `@decky/api` 1.2.0 (LGPL-2.1, https://github.com/SteamDeckHomebrew/loader-api,
unchanged; licence text in `licenses/decky-api-LGPL-2.1.txt`); its source is in the npm package. It also contains `qrcode.react` 4.2.0 (ISC, https://github.com/zpao/qrcode.react, `licenses/qrcode.react-ISC.txt`), which draws the QR code, and in it the QR Code generator of Project Nayuki (MIT, https://www.nayuki.io/page/qr-code-generator-library, `licenses/qr-code-generator-MIT.txt`). `@decky/ui` and React are not bundled, Decky provides them. The build tools (rollup,
TypeScript, `@decky/rollup`) are locked in `plugin/pnpm-lock.yaml` and not part of the plugin.

## Used where it is already installed

On SteamOS Python, libX11, cairo and PipeWire's tools. The source can also use the Claude Code CLI of whoever has it (Anthropic's terms); the published menu does not offer that.

## Pictures

`docs/images/header.jpg`, made on 2026-12-30. The scene was generated locally with Z-Image Turbo (Tongyi-MAI, Apache-2.0); no existing game,
character or product was named in the prompt. The eyes are drawn after our own overlay. The lettering is set in Righteous (Astigmatic, SIL Open Font
License 1.1); only the finished picture contains it, not the font.

`docs/images/talk.jpg`, `docs/images/ask.jpg` and `docs/images/moods.png`, made on 2026-12-30, and `docs/images/note.jpg` and `docs/images/recall.jpg`, made on 2027-01-02, are illustrations and not captures of a real game: eyes and bubble are drawn by our own code with
the font of the Deck, the dialogue is an example, and the scene was generated locally with Z-Image Turbo (Apache-2.0).
