"""Scan a repository for committed secrets. Exit 1 with one line per finding (file:line and the kind, never the
value). Used by the secret-scan recipe."""

import re
import subprocess
import sys

PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    "Anthropic API key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
}

root = sys.argv[1] if len(sys.argv) > 1 else "."
files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.split()
found = []
for rel in files:
    try:
        text = open(f"{root}/{rel}", encoding="utf-8").read()
    except (UnicodeDecodeError, OSError):
        continue
    for n, line in enumerate(text.splitlines(), 1):
        for kind, rx in PATTERNS.items():
            if rx.search(line):
                found.append(f"{rel}:{n}: {kind}")
print("\n".join(found) or f"no secrets in {len(files)} tracked files")
sys.exit(1 if found else 0)
