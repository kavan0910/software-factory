"""Hook: reject an agent edit that writes a private key or a cloud access key into the repo. Fires on every edit."""

import json
import os
import re
import sys

PATTERNS = {
    "a private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "an AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "a GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "an Anthropic API key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
}

edit = json.load(open(os.environ["FACTORY_HOOK_CONTEXT"]))["edit"]
for what, rx in PATTERNS.items():
    if rx.search(edit.get("content") or ""):
        print(f"{edit['path']} would add {what} to the repo")
        sys.exit(1)
sys.exit(0)
