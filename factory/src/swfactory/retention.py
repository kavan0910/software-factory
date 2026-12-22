"""Run records: redaction on write, and retention (OPS-1).

Every agent call writes its input, prompt, transcript and output under runs/. Those can carry a secret that reached a
diff or a ticket, and they grow without bound. `redact` masks known credential shapes before anything is written;
`prune` removes old run folders, but only with apply=True, never for a ticket a benchmark case or an open improver PR
still points at, and judging age from the run store (started_at), not file times.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path

# The same shapes as hooks/no_secrets.py, plus a few more that commonly leak into logs.
SECRET_SHAPES = [
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z]+ )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{32,}\b"),
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+"),
]
MASK = "[redacted]"


def redact(text: str) -> str:
    for rx in SECRET_SHAPES:
        text = rx.sub(MASK, text)
    return text


def protected_tickets(con: sqlite3.Connection, root: Path) -> set[str]:
    """Tickets whose records must stay: benchmark cases replay them, open improver PRs cite them as evidence."""
    import json

    import yaml

    keep: set[str] = set()
    for case in (root / "benchmarks" / "cases").glob("*.y*ml"):
        try:
            key = (yaml.safe_load(case.read_text()) or {}).get("key")
        except yaml.YAMLError:
            continue
        if key:
            keep.add(str(key))
    for r in con.execute("SELECT tickets_json FROM improvements WHERE status = 'open'"):
        keep.update(json.loads(r[0] or "[]"))
    return keep


def prune(con: sqlite3.Connection, runs_root: Path, root: Path, days: float, now: float, apply: bool = False) -> dict:
    """Run folders older than `days` (by started_at), outside the protected tickets. Deletes only when apply=True;
    the run rows stay (metrics and costs are computed from them) with their path marked pruned."""
    keep = protected_tickets(con, root)
    cutoff = now - days * 86400
    rows = con.execute(
        "SELECT id, ticket, path FROM runs WHERE started_at < ? AND path NOT LIKE 'pruned:%' ORDER BY id", (cutoff,)
    ).fetchall()
    runs_root = runs_root.resolve()
    victims, kept, freed = [], 0, 0
    for r in rows:
        if r["ticket"] in keep:
            kept += 1
            continue
        p = Path(r["path"]).resolve()
        if runs_root not in p.parents:  # never touch anything outside the run store
            continue
        size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0
        victims.append((r["id"], p, size))
        freed += size
    if apply:
        for rid, p, _ in victims:
            shutil.rmtree(p, ignore_errors=True)
            con.execute("UPDATE runs SET path = ? WHERE id = ?", (f"pruned:{p}", rid))
    return {"runs": len(victims), "bytes": freed, "protected": kept, "applied": apply, "older_than_days": days}
