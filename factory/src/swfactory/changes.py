"""A ticket's code change as data the console can draw: files, hunks and numbered lines, parsed from a git patch.

`runs/<ticket>/changes.patch` is the whole branch against the commit it started from, written at every verify. (The
older `diff.patch` holds only what was not committed yet; it is the fallback for tickets built before this existed.)
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_LINES_PER_FILE = 1500
MAX_LINES = 8000
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")


def patch_of(run_dir: Path) -> str | None:
    for name in ("changes.patch", "diff.patch"):
        p = run_dir / name
        if p.is_file():
            return p.read_text(errors="replace")
    return None


def _path(raw: str) -> str | None:
    """The path on a ---/+++ line. git quotes unusual names; /dev/null means the file is not on that side."""
    raw = raw.rstrip("\t")
    if raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1].encode("latin-1", "replace").decode("unicode_escape").encode("latin-1", "replace").decode()
    return None if raw == "/dev/null" else raw[2:] if raw[:2] in ("a/", "b/") else raw


def parse(patch: str) -> dict:
    """{files: [{path, old_path, status, binary, added, removed, hunks, hidden_lines}], added, removed}.

    Counts always cover the whole change. Lines beyond the limits are counted in `hidden_lines`, never just dropped."""
    files: list[dict] = []
    total = 0
    for section in re.split(r"(?m)^(?=diff --git )", patch):
        if not section.startswith("diff --git "):
            continue  # the --stat header
        lines = section.split("\n")
        m = re.match(r'diff --git "?a/(.*?)"? "?b/(.*?)"?$', lines[0])
        f = {
            "path": m.group(2) if m else lines[0][11:],
            "old_path": None,
            "status": "changed",
            "binary": False,
            "added": 0,
            "removed": 0,
            "hunks": [],
            "hidden_lines": 0,
        }
        hunk, shown, old, new = None, 0, 0, 0
        for ln in lines[1:]:
            h = _HUNK.match(ln)
            if h:
                old, new = int(h.group(1)), int(h.group(2))
                hunk = {"heading": h.group(3), "lines": []}
                f["hunks"].append(hunk)
            elif hunk is None:
                if ln.startswith("new file"):
                    f["status"] = "added"
                elif ln.startswith("deleted file"):
                    f["status"] = "deleted"
                elif ln.startswith("rename from "):
                    f["status"], f["old_path"] = "renamed", ln[12:]
                elif ln.startswith("rename to "):
                    f["path"] = ln[10:]
                elif ln.startswith("+++ ") or (ln.startswith("--- ") and f["status"] == "deleted"):
                    f["path"] = _path(ln[4:]) or f["path"]
                elif ln.startswith(("Binary files ", "GIT binary patch")):
                    f["binary"] = True
            elif ln[:1] in ("+", "-", " "):
                sign = ln[0]
                row = [sign, old if sign != "+" else None, new if sign != "-" else None, ln[1:]]
                old += sign != "+"
                new += sign != "-"
                f["added"] += sign == "+"
                f["removed"] += sign == "-"
                if shown < MAX_LINES_PER_FILE and total < MAX_LINES:
                    hunk["lines"].append(row)
                    shown += 1
                    total += 1
                else:
                    f["hidden_lines"] += 1
        f["hunks"] = [h for h in f["hunks"] if h["lines"]]
        files.append(f)
    return {"files": files, "added": sum(f["added"] for f in files), "removed": sum(f["removed"] for f in files)}
