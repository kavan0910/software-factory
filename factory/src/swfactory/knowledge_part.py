"""Which knowledge part this factory uses, and how it is kept in step with the factory.

`subsystems.knowledge` in factory.yaml:

    builtin          ours (packages/knowledge), in a database of its own beside the factory's
    off              none: no documents, map or decisions, and no page for them. What was stored stays where it is
    package.mod:make another one: `make(settings)` gives an object that does what swf_records.parts.Knowledge says

`off` has to be said. A part that is asked for and can't be loaded stops the factory from starting: decisions hold plans
back, so doing without them by accident would let through what a person was meant to see.

The factory owns the projects and repos, and the part keeps a copy. `part()` brings it up to date before anything is
asked, so a repo or a document that was taken off a project is not served from an old copy.
"""

from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path

from swf_records.parts import Knowledge, Project, Repo

from . import db, knowledge_tables, moving, parts

ADOPT = "knowledge:adopt"  # control: the project that takes the documents from before there were projects
SEEN = "knowledge:events"  # control: the last event of the part that is in the factory's own list


class KnowledgeOff(ValueError):
    """This factory has no knowledge base of ours to look after."""


class KnowledgeUnavailable(RuntimeError):
    """The part that factory.yaml asks for can't be used. Nothing goes on without it."""


def problem(name: str) -> str | None:
    """Why the part `subsystems.knowledge` names can't be loaded, without opening anything."""
    return parts.problem("knowledge", name)


def part(f, con, clock=time.time) -> Knowledge | None:
    """The part, up to date with this factory's projects. None when it is off. One per connection."""
    name = f.spec.subsystems.knowledge
    if name == "off":
        return None
    kept = vars(con).get("knowledge")
    if kept is None or kept[0] != name:
        if why := problem(name):
            raise KnowledgeUnavailable(why)
        kept = (name, _builtin(f, con) if name == "builtin" else _other(f, name))
        vars(con)["knowledge"] = kept
    p = kept[1]
    if name == "builtin":
        p.settings, p.clock = f.spec, clock
    p.know(lambda: snapshot(f, con))
    if name == "builtin" and (first := db.get_control(con, ADOPT)):
        from swf_knowledge.tables import adopt

        adopt(p.con, first)
        con.execute("DELETE FROM control WHERE key = ?", (ADOPT,))
    return p


def builtin(f, con, clock=time.time):
    """Our own part, for the pages and commands that look after it. KnowledgeOff when there is another, or none."""
    if f.spec.subsystems.knowledge != "builtin":
        raise KnowledgeOff("this factory does not use the built-in knowledge base (subsystems.knowledge)")
    return part(f, con, clock)


def snapshot(f, con) -> tuple[list[Project], list[Repo]]:
    """The projects and repos there are now. The console's repos are read from the database and not from `f`: another
    process may have added or removed one since `f` was loaded, and two processes must not disagree."""
    of: dict[str, list[str]] = {}
    for r in con.execute("SELECT project, repo FROM project_repos ORDER BY project, position"):
        of.setdefault(r["project"], []).append(r["repo"])
    rows = con.execute("SELECT id, name, created_at FROM projects ORDER BY id")
    projects = [Project(r["id"], r["name"], tuple(of.get(r["id"], ())), r["created_at"]) for r in rows]
    repos = {n: Repo(n, s.url, s.default_branch) for n, s in f.spec.repos.items() if n not in f.added_repos}
    for r in con.execute("SELECT name, url, default_branch FROM extra_repos ORDER BY name"):
        repos.setdefault(r["name"], Repo(r["name"], r["url"], r["default_branch"]))
    return projects, list(repos.values())


def _other(f, name: str) -> Knowledge:
    try:
        return parts.make("knowledge", name, f.spec, Knowledge)
    except parts.BadPart as e:
        raise KnowledgeUnavailable(str(e)) from None


def home(con) -> Path | None:
    """The part's database file, beside this factory's."""
    return moving.home(con, "knowledge")


def _builtin(f, con):
    from swf_knowledge import Knowledge as Ours
    from swf_knowledge import tables

    from . import confluence

    path = home(con)
    many = isinstance(con, db.PerThread)  # the console: one connection for each of its threads, here too
    kcon = (tables.connect_per_thread if many else tables.connect)(path or ":memory:")
    hand_over(con, kcon, lambda: snapshot(f, con))
    return Ours(
        kcon,
        f.spec,
        stores=f.path(f.spec.paths.work) / "maps",
        wiki=lambda: confluence.connect(f, con),
        connected=lambda: confluence.settings(f, con) is not None,
        start_sync=lambda project: confluence.start_sync(f, project),
    )


# The rows from before the part had a database of its own (knowledge_tables.py, moving.py).
ROWS = moving.Rows(
    "knowledge",
    ("kb_docs", "kb_chunks", "kb_spaces", "map_repos", "map_facts", "decisions"),
    numbers=("kb_docs", "kb_chunks"),
)


def hand_over(con, kcon, read) -> bool:
    from swf_knowledge import tables

    try:
        return moving.hand_over(con, kcon, dataclasses.replace(ROWS, before=lambda own: tables.know(own, read)))
    except moving.CantMove as e:
        raise KnowledgeUnavailable(str(e)) from None


# ------------------------------------------------------------------------------------------------ its events


def hear(con, p) -> None:
    """Copy what our part recorded since last time to the factory's events, where people look. Each one once."""
    last = int(db.get_control(con, SEEN) or 0)
    if not p.con.execute("SELECT 1 FROM events WHERE id > ? LIMIT 1", (last,)).fetchone():
        return
    with db.transaction(con):
        last = int(db.get_control(con, SEEN) or 0)
        for r in p.con.execute("SELECT * FROM events WHERE id > ? ORDER BY id", (last,)).fetchall():
            db.event(con, r["ticket"], r["kind"], r["at"], **json.loads(r["detail"]))
            last = r["id"]
        db.set_control(con, SEEN, str(last))


def forget(con, project: str) -> None:
    """A project is about to be deleted, and its knowledge is still in the factory's database because the part was
    never on. When the part has its own, `know` sees to it."""
    if moving.still_here(con, ROWS):
        knowledge_tables.release(con, project)


def adopt(con, project: str) -> None:
    """The first start made the first project: what was stored before is its. Done when the part is next used."""
    db.set_control(con, ADOPT, project)
