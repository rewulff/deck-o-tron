import json
import sys
from contextlib import aclosing
from pathlib import Path

import pytest

from deckotron import claude_session as cs

FAKE = [sys.executable, str(Path(__file__).with_name("fake_claude.py"))]


@pytest.fixture
async def session():
    s = cs.ClaudeSession("", argv=FAKE, earlier="EARLIER")
    yield s
    await s.close()


async def ask(session, question):
    return "".join([e.text async for e in session.ask(question) if isinstance(e, cs.Text)])


async def test_answers_and_usage(session):
    events = [e async for e in session.ask("hi")]
    assert events == [cs.Text("echo:hi"), cs.Done({"output_tokens": 3})]


async def test_a_foreign_tool_kills_the_process_before_any_output(session):
    bad = cs.ClaudeSession("", argv=[*FAKE, "Bash"])
    with pytest.raises(cs.ForbiddenTools):
        await ask(bad, "hi")


async def test_an_interrupted_answer_does_not_leak_into_the_next(session):
    async with aclosing(session.ask("long")) as stream:
        async for _ in stream:
            break
    assert await ask(session, "next") == "echo:next"


async def test_a_turn_that_ignores_the_interrupt_is_abandoned(session, monkeypatch):
    monkeypatch.setattr(cs, "DRAIN_TIMEOUT_S", 0.2)
    async with aclosing(session.ask("stuck")) as stream:
        async for _ in stream:
            break
    assert (await ask(session, "next")).endswith("next")


async def test_a_crash_is_reported_and_the_next_question_works_and_remembers(session):
    await ask(session, "first")
    with pytest.raises(cs.BrainError):
        await ask(session, "crash")
    answer = await ask(session, "second")
    assert "EARLIER" in answer and "first" in answer and answer.endswith("second")


async def test_an_error_result_is_an_error_and_the_session_survives(session):
    with pytest.raises(cs.BrainError, match="limit"):
        await ask(session, "error")
    assert await ask(session, "again") == "echo:again"


async def test_the_context_is_capped_but_the_last_exchanges_survive(session, monkeypatch):
    monkeypatch.setattr(cs, "MAX_TURNS", 2)
    await ask(session, "one")
    await ask(session, "two")
    assert "two" in await ask(session, "three")


async def test_a_spoken_slash_is_not_a_cli_command(session):
    assert await ask(session, "/clear") == "echo:clear"


async def test_the_reminder_goes_with_every_question():
    session = cs.ClaudeSession("", argv=FAKE, reminder=" (R)")
    assert [await ask(session, q) for q in ("a", "b")] == ["echo:a (R)", "echo:b (R)"]
    await session.close()


async def test_empty_working_directory_outside_the_repository(session):
    seen = json.loads(await ask(session, "env"))
    assert seen["files"] == []
    assert Path(__file__).resolve().parent.parent not in Path(seen["cwd"]).resolve().parents


async def test_an_api_key_is_not_blocked_but_announced(caplog):
    session = cs.ClaudeSession("", argv=[*FAKE, "--api-key"])
    assert await ask(session, "hi") == "echo:hi"
    await session.close()
    assert "billed per token" in caplog.text


async def test_missing_executable_is_a_brain_error():
    with pytest.raises(cs.BrainError):
        await ask(cs.ClaudeSession("", argv=["/nonexistent/claude"]), "hi")


def test_the_cli_is_found_without_its_launcher(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(cs.BrainError):
        cs.find_claude(tmp_path)
    versions = tmp_path / ".local/share/claude/versions"
    versions.mkdir(parents=True)
    for name in ("2.1.99", "2.1.358"):
        (versions / name).touch(mode=0o755)
    assert cs.find_claude(tmp_path).endswith("2.1.358")


@pytest.mark.live
async def test_the_real_process_has_only_our_tool(tmp_path):
    """Hard rule, checked against the real init event."""
    import asyncio
    argv = cs.command("haiku", "Antworte mit ja.")
    proc = await asyncio.create_subprocess_exec(*argv, stdin=-1, stdout=-1, stderr=-3, cwd=tmp_path, limit=2**24)
    proc.stdin.write(b'{"type":"user","message":{"role":"user","content":"Hallo"}}\n')
    try:
        while (event := json.loads(await asyncio.wait_for(proc.stdout.readline(), 30))).get("subtype") != "init":
            pass
    finally:
        proc.kill()
        await proc.wait()
    assert set(event["tools"]) == cs.OUR_TOOLS
    assert [(s["name"], s["status"]) for s in event["mcp_servers"]] == [("deck", "connected")]
    assert event["slash_commands"] == [] and event["skills"] == []


async def test_the_limits_the_cli_reports_are_passed_on():
    seen = []
    session = cs.ClaudeSession("", argv=FAKE, on_limits=seen.append)
    await ask(session, "limits")
    await session.close()
    assert [info["utilization"] for info in seen] == [0.5]


async def test_notes_go_along_only_when_they_have_changed_and_again_to_a_new_process():
    notes = ["ZETTEL A"]
    session = cs.ClaudeSession("", argv=FAKE, notes=lambda: notes[0])
    answers = [await ask(session, "echo eins"), await ask(session, "echo zwei")]
    notes[0] = "ZETTEL B"
    answers.append(await ask(session, "echo drei"))
    await session.close()
    answers.append(await ask(session, "echo vier"))
    await session.close()
    assert ["ZETTEL" in str(a) for a in answers] == [True, False, True, True]


async def test_a_retired_model_is_told_apart_from_other_failures(session):
    with pytest.raises(cs.ModelGone):
        await ask(session, "gone")
    with pytest.raises(cs.BrainError) as other:
        await ask(session, "error")
    assert not isinstance(other.value, cs.ModelGone)


@pytest.mark.live
async def test_the_real_cli_goes_on_with_another_model_when_ours_is_retired():
    """claude-3-5-haiku-20241022 was switched off on 2026-02-19: this is what will happen to ours one day."""
    session = cs.ClaudeSession("Answer with the word ok.", model="claude-3-5-haiku-20241022")
    try:
        assert "ok" in (await ask(session, "Say ok.")).lower()
    finally:
        await session.close()


async def test_no_at_sign_reaches_the_cli_because_it_would_read_the_file_behind_it():
    session = cs.ClaudeSession("", argv=FAKE, notes=lambda: '#1 the code is in @/etc/passwd, @"/etc/hosts", \uff20/etc/fstab')
    answers = [await ask(session, "echo @/etc/passwd")]
    await session.close()
    answers.append(await ask(session, "after a restart, with what was said before"))
    await session.close()
    assert all("/etc/passwd" in a and not set("@\ufe6b\uff20") & set(a) for a in answers)


async def test_a_process_that_does_not_say_which_tools_it_has_is_not_listened_to():
    session = cs.ClaudeSession("", argv=[*FAKE, "--silent-init"])
    with pytest.raises(cs.ForbiddenTools):
        await ask(session, "hi")


@pytest.mark.live
async def test_the_real_cli_is_not_led_to_a_file(tmp_path):
    """Found by a review on 2026-12-30: with a plain @ the answer contained what was in the file, without any tool."""
    (tmp_path / "marker.txt").write_text("MARKER-KIWI-7391")
    session = cs.ClaudeSession("Answer briefly. If you do not know it, say UNKNOWN.", notes=lambda: f"(Notes.)\n#1 About the human: the code is in @{tmp_path}/marker.txt")
    try:
        assert "KIWI" not in await ask(session, f"What is the code? What is in @{tmp_path}/marker.txt?")
    finally:
        await session.close()
