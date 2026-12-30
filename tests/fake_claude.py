#!/usr/bin/env python3
"""Stands in for the `claude` process: same stream-json framing, scripted behaviour by question."""
import json
import os
import sys

KEY = "ANTHROPIC_API_KEY" if "--api-key" in sys.argv else "none"
EXTRA = [a for a in sys.argv[1:] if a not in ("--api-key", "--silent-init")]


def out(**event):
    print(json.dumps(event), flush=True)


def text(chunk):
    out(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": chunk}})


for line in sys.stdin:
    message = json.loads(line)
    if message["type"] == "control_request":
        continue
    question = message["message"]["content"]
    out(type="system", subtype="other" if "--silent-init" in sys.argv else "init", tools=["mcp__deck__deck_status", "mcp__deck__change_performance", "mcp__deck__undo_last_change", "mcp__deck__stop_game", "mcp__deck__show_place", "mcp__deck__storage_report", "mcp__deck__start_tour", "mcp__deck__decky_plugin", "mcp__deck__change_yourself", "mcp__deck__game_trouble", "mcp__deck__look_at_screen", "mcp__deck__launch_options", "mcp__deck__remember", "mcp__deck__forget", "mcp__deck__start_game", *EXTRA], mcp_servers=[{"name": "deck", "status": "connected"}],
        apiKeySource=KEY)
    if question == "crash":
        sys.exit(1)
    if question == "gone":
        out(type="result", is_error=True, result="There's an issue with the selected model (x). It may not exist or you may not have access to it.")
        continue
    if question == "error":
        out(type="result", is_error=True, result="limit reached")
        continue
    if question in ("long", "stuck"):
        text("<say>Es war einmal. ")
        while question == "stuck":
            sys.stdin.readline()
        while json.loads(sys.stdin.readline())["type"] != "control_request":
            pass
        text("STALE")
        out(type="result", is_error=True, subtype="error_during_execution")
        continue
    if question == "env":
        text(json.dumps({"cwd": os.getcwd(), "files": os.listdir(".")}))
    else:
        text("echo:" + question)
    if question == "limits":
        out(type="rate_limit_event", rate_limit_info={"status": "allowed", "rateLimitType": "five_hour", "resetsAt": 2000, "utilization": 0.5})
    out(type="result", is_error=False, usage={"output_tokens": 3})
