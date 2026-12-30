#!/usr/bin/env python3
"""Stands in for `claude auth …`: same words and pipes as Claude Code 2.1.358, no network."""
import json
import os
import subprocess
import sys

mode = os.environ.get("FAKE_LOGIN", "")
signed_out = os.environ.get("FAKE_SIGNED_OUT", "")          # a file that says so
if sys.argv[2] == "logout":
    if mode != "stuck":
        open(signed_out, "w").close()
    print("Successfully logged out" if mode != "stuck" else "no permission")
    sys.exit(0)
if mode != "broken" and signed_out and os.path.exists(signed_out):
    mode = "out"
if sys.argv[2] == "status":
    print("broken" if mode == "broken" else json.dumps({"loggedIn": mode != "out", "email": "someone@example.com", "subscriptionType": "max", "orgId": "secret-org"}))
    sys.exit(0)
print("Opening browser to sign in…", flush=True)
if mode != "nobrowser":
    subprocess.run([os.environ["BROWSER"], "https://claude.com/cai/oauth/authorize?redirect_uri=http%3A%2F%2Flocalhost%3A1%2Fcallback"], check=True)
host = "evil.example" if mode == "evil" else "claude.ai"
print(f"If the browser didn't open, visit:\nhttps://{host}/oauth/authorize?z-abc", flush=True)
print("Paste code here if prompted > ", end="", flush=True)
for line in sys.stdin:
    if line.strip() == "good#code":
        print("Login successful.", flush=True)
        sys.exit(0)
    if line.strip() == "expired#code":
        print("Couldn't log in: expired", flush=True)
        sys.exit(1)
    print("That doesn't look like the full code.", flush=True)
