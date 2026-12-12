"""Compare the OpenAPI document the app serves with the committed contract. Exit 1 listing added, removed and
changed operations. Run from the backend directory with the app importable (`uv run python ...`)."""

import json
import sys
from pathlib import Path

from app.main import create_app

served = create_app().openapi()
path = Path(sys.argv[1])
if not path.exists():
    print(f"No committed contract at {path}. Commit the served document there to start tracking drift:")
    print(f"  {len(served.get('paths', {}))} paths are served today.")
    sys.exit(1)
committed = json.loads(path.read_text())


def ops(doc):
    return {f"{m.upper()} {p}": spec for p, item in doc.get("paths", {}).items() for m, spec in item.items()}


a, b = ops(served), ops(committed)
added, removed = sorted(a.keys() - b.keys()), sorted(b.keys() - a.keys())
changed = sorted(k for k in a.keys() & b.keys() if json.dumps(a[k], sort_keys=True) != json.dumps(b[k], sort_keys=True))
for label, items in (("added", added), ("removed", removed), ("changed", changed)):
    for k in items:
        print(f"{label}: {k}")
if added or removed or changed:
    sys.exit(1)
print(f"contract matches ({len(a)} operations)")
