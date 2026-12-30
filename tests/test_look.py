"""Taking a picture of the game, with stand-ins for SteamOS' two programs."""
import pytest

from deckotron.deck import look, status

PNG = b"\x89PNG" + b"x" * 50 + look.PNG_END


@pytest.fixture
def deck(tmp_path, monkeypatch):
    tools, memory = tmp_path / "bin", tmp_path / "run"
    tools.mkdir()
    memory.mkdir()

    def tool(name, script):
        (tools / name).write_text("#!/bin/sh\n" + script)
        (tools / name).chmod(0o755)
    (tmp_path / "picture").write_bytes(PNG)
    # like gamescope: the command ends first, the file grows afterwards
    tool("gamescopectl", f'[ "$1" = screenshot ] || exit 1\n(head -c 20 "{tmp_path}/picture" > "$2"; sleep 0.1; cat "{tmp_path}/picture" > "$2") >/dev/null 2>&1 &\n')
    tool("gst-launch-1.0", "printf '\\377\\330jpeg\\377\\331'")
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(memory))
    monkeypatch.setattr(look, "WAIT_S", 20)         # a busy computer is not what is tested
    return tool, memory


async def test_the_picture_is_small_complete_and_leaves_nothing_behind(deck):
    assert await look.Screen().take() == (b"\xff\xd8jpeg\xff\xd9", "image/jpeg")
    assert list(deck[1].iterdir()) == []


async def test_without_a_jpeg_the_whole_png_is_used(deck):
    deck[0]("gst-launch-1.0", "exit 1")
    assert await look.Screen().take() == (PNG, "image/png")


async def test_if_no_picture_comes_it_ends_and_leaves_nothing(deck, monkeypatch):
    monkeypatch.setattr(look, "WAIT_S", 0.2)
    deck[0]("gamescopectl", "exit 0")
    with pytest.raises(TimeoutError):
        await look.Screen().take()
    assert list(deck[1].iterdir()) == []


@pytest.mark.parametrize("focused,game", [(0, None), (769, None), (620, "Portal 2"), (5, "the game")])
def test_only_a_game_in_front_counts(monkeypatch, focused, game):
    monkeypatch.setattr(status, "properties", lambda: {"GAMESCOPE_FOCUSED_APP": focused})
    monkeypatch.setattr(status, "library", lambda home: {620: "Portal 2"})
    assert look.Screen().game() == game
