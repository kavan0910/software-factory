"""Commentable artifacts (Phase 11, R6.5).

The spec, plan, report and postmortem are saved as versioned artifacts (Markdown). A person comments on a line with a
type: `question`, `change` or `blocker`. A comment reaches the artifact's owning agent at its next turn (like a
steering note, never posted to the tracker). A `change` or `blocker` on the spec or plan while it waits for approval
revises it: the owner writes the next version with the comment in hand.
"""

from __future__ import annotations

import json

from . import db

OWNER = {"spec": "pm", "plan": "lead", "report": "lead", "postmortem": "lead"}  # kind -> role; the stage is the kind
TYPES = ("question", "change", "blocker")


def save(con, ticket: str, kind: str, body: str, at: float) -> int:
    last = con.execute(
        "SELECT version, body FROM artifacts WHERE ticket = ? AND kind = ? ORDER BY version DESC LIMIT 1",
        (ticket, kind),
    ).fetchone()
    if last and last["body"] == body:
        return last["version"]
    version = (last["version"] if last else 0) + 1
    con.execute(
        "INSERT INTO artifacts (ticket, kind, version, body, created_at) VALUES (?, ?, ?, ?, ?)",
        (ticket, kind, version, body, at),
    )
    return version


def comment(
    con, ticket: str, kind: str, version: int, line: int | None, type_: str, body: str, by: str, at: float
) -> dict:
    if kind not in OWNER:
        raise ValueError(f"no artifact kind {kind!r} (one of {', '.join(OWNER)})")
    if type_ not in TYPES:
        raise ValueError(f"comment type must be one of {', '.join(TYPES)}")
    if not body.strip():
        raise ValueError("empty comment")
    art = con.execute(
        "SELECT body FROM artifacts WHERE ticket = ? AND kind = ? AND version = ?", (ticket, kind, version)
    ).fetchone()
    if art is None:
        raise KeyError(f"{ticket} has no {kind} v{version}")
    lines = art["body"].splitlines()
    if line is not None and not 1 <= line <= len(lines):
        raise ValueError(f"line {line} is outside {kind} v{version} (1-{len(lines)})")
    cur = con.execute(
        "INSERT INTO artifact_comments (ticket, kind, version, line, type, body, by, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (ticket, kind, version, line, type_, body.strip(), by, at),
    )
    db.event(con, ticket, "artifact_comment", at, artifact=kind, version=version, line=line, type=type_, by=by)
    return {"ok": True, "id": cur.lastrowid, "owner": OWNER[kind], "delivered": "at the owner's next turn"}


def unread(con, ticket: str, role: str, stage: str) -> list[dict]:
    kinds = [k for k, r in OWNER.items() if r == role and k == stage]
    if not kinds:
        return []
    q = ",".join("?" * len(kinds))
    out = []
    for c in con.execute(
        f"SELECT c.*, a.body AS art FROM artifact_comments c JOIN artifacts a ON a.ticket = c.ticket"
        f" AND a.kind = c.kind AND a.version = c.version WHERE c.ticket = ? AND c.read_at IS NULL"
        f" AND c.kind IN ({q}) ORDER BY c.id",
        (ticket, *kinds),
    ):
        lines = c["art"].splitlines()
        out.append(
            {
                "id": c["id"],
                "artifact": f"{c['kind']} v{c['version']}",
                "line": c["line"],
                "quote": lines[c["line"] - 1] if c["line"] and c["line"] <= len(lines) else None,
                "type": c["type"],
                "comment": c["body"],
                "by": c["by"],
            }
        )
    return out


def pending_revisions(con, ticket: str, kind: str) -> list[dict]:
    """Unread change/blocker comments on the latest version of an artifact (they revise it)."""
    return [
        dict(r)
        for r in con.execute(
            "SELECT * FROM artifact_comments WHERE ticket = ? AND kind = ? AND read_at IS NULL"
            " AND type IN ('change', 'blocker') AND version = (SELECT MAX(version) FROM artifacts WHERE ticket = ?"
            " AND kind = ?) ORDER BY id",
            (ticket, kind, ticket, kind),
        )
    ]


def mark_read(con, ids: list[int], by: str, at: float) -> None:
    for i in ids:
        con.execute("UPDATE artifact_comments SET read_at = ?, read_by = ? WHERE id = ?", (at, by, i))


def versions(con, ticket: str) -> list[dict]:
    rows = con.execute("SELECT * FROM artifacts WHERE ticket = ? ORDER BY kind, version", (ticket,)).fetchall()
    comments = con.execute("SELECT * FROM artifact_comments WHERE ticket = ? ORDER BY id", (ticket,)).fetchall()
    return [
        {
            "kind": r["kind"],
            "version": r["version"],
            "owner": OWNER.get(r["kind"]),
            "body": r["body"],
            "created_at": r["created_at"],
            "comments": [dict(c) for c in comments if c["kind"] == r["kind"] and c["version"] == r["version"]],
        }
        for r in rows
    ]


def plan_md(plan: dict) -> str:
    lines = [f"# Plan (size {plan.get('size', '?')})", ""]
    for s in plan.get("subtasks", []):
        files = f" — {', '.join(s.get('files', []))}" if s.get("files") else ""
        lines.append(f"- {s['id']} [{s['owner']}] {s['title']}{files}")
    if plan.get("flag"):
        lines.append(f"- Feature flag: {plan['flag']}")
    for r in plan.get("risks", []):
        lines.append(f"- Risk: {r}")
    for b in plan.get("pattern_breaks", []):
        lines.append(f"- Pattern break: {json.dumps(b)}")
    for d in plan.get("decisions", []):
        lines.append(f"- Decision {d['decision']}: {d['answer']}. {d['why']}")
    for b in plan.get("breaks", []):
        lines.append(f"- Breaks {b['route']} on purpose: {b['why']}")
    return "\n".join(lines) + "\n"
