"""The map and the decisions as records, for any tool that reads them."""

from __future__ import annotations

import sqlite3

from swf_records import Component, Decision

from .decisions import listed
from .system_map import Scope


def components(con: sqlite3.Connection, project: str) -> list[Component]:
    """The project's repos as the system map last read them, as that project may see them."""
    scope = Scope(con, project)
    return [
        Component(
            name=r.name,
            repo=r.name,
            **{k: r.about.get(k) or "" for k in ("kind", "owner", "purpose")},
            depends_on=[d["name"] for d in scope.depends_on(r)],
            provides=r.about.get("provides", []),
            hosts=r.about.get("hosts", []),
            serves=[x.op for x in r.routes.values()],
            calls=list(dict.fromkeys(c.op for c in r.calls)),
            commit=r.sha or "",
        )
        for r in scope.repos
    ]


def decisions(con: sqlite3.Connection, project: str, now: float) -> list[Decision]:
    same = ("title", "context", "status", "temporary", "target", "review_when", "paths", "proposed_by", "proposed_at")
    return [
        Decision(
            id=str(d["id"]),
            **{k: d[k] for k in same},
            repo=d["repo"] or "",
            review_by=d["review_by"] or "",
            supersedes=str(d["supersedes"] or ""),
            decided_by=d["decided_by"] or "",
            decided_at=d["decided_at"],
        )
        for d in listed(con, project, now)
    ]
