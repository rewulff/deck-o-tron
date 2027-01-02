"""Small models are recognised by their name and asked with settings that fit them."""

import pytest

from deckotron.small import is_small, settings, tuned


@pytest.mark.parametrize(("model", "small"), [
    ("qwen3.5:4b", True), ("gemma4:e4b", True), ("local-llm/NVIDIA-Nemotron-3.5-Bolt-E4B-MLX-4bit", True), ("Ternary-Bonsai-2-4B-Q2_0.gguf", True),
    ("gemma-4-12B-it", True), ("local-llm/Qwen4-35B-A3B-oQ4e-mtp:low", False), ("llama-3.3-70b", False), ("deepseek-flash", False), ("some-model-4bit", False), ("", False)])
def test_whether_a_model_is_small_stands_in_its_name(model, small):
    assert is_small(model) is small


def test_the_same_model_gets_the_same_settings_whatever_the_server_calls_it():
    assert settings("gemma4:e4b") == settings("local-llm/gemma-4-E4B-it-MLX-4bit") != {}


def test_the_user_knows_better_than_the_name():
    assert settings("gemma4:latest") == {} and settings("gemma4:latest", True) == settings("gemma4:e4b") and settings("gemma4:e4b", False) == {}


def test_large_models_are_asked_as_before():
    body = {"model": "x", "messages": [], "temperature": 1}
    assert settings("Qwen4-35B-A3B") == settings("deepseek-flash") == {} and tuned(body, {}) == body


def test_every_small_model_is_told_not_to_think_unless_its_maker_wants_it():
    assert tuned({"messages": [], "reasoning_effort": "low"}, settings("unheard-of-3b"))["reasoning_effort"] == "none"
    assert "reasoning_effort" not in tuned({"messages": [{"role": "system", "content": "P"}], "reasoning_effort": "low"}, settings("Marlin-4B-Q4_K_M"))


def test_it_is_calmer_when_the_form_is_fixed_and_leaves_out_what_the_maker_does_not_want():
    values = {"temperature": 1.0, "reasoning_effort": None, "choose": {"temperature": 0.1}}
    asked = {"messages": [], "reasoning_effort": "low"}
    assert tuned(asked, values) == {"messages": [], "temperature": 1.0}
    assert tuned(asked | {"tool_choice": "required"}, values)["temperature"] == 0.1


def test_the_line_of_the_maker_stands_in_front_and_the_talk_itself_stays_as_it_was():
    talk = [{"role": "system", "content": "you are"}, {"role": "user", "content": "hi"}]
    assert tuned({"messages": talk}, {"system": "Think."})["messages"][0]["content"] == "Think.\n\nyou are"
    assert talk[0]["content"] == "you are"
