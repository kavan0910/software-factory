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

import hashlib
import importlib
import importlib.util
import json
import sqlite3
import time
from pathlib import Path

from swf_records.parts import Knowledge, Project, Repo

from . import db, knowledge_tables

ADOPT = "knowledge:adopt"  # control: the project that takes the documents from before there were projects
SEEN = "knowledge:events"  # control: the last event of the part that is in the factory's own list
MOVED = "from-factory"  # in the part's control table: the factory's rows are here


class KnowledgeOff(ValueError):
    """This factory has no knowledge base of ours to look after."""


class KnowledgeUnavailable(RuntimeError):
    """The part that factory.yaml asks for can't be used. Nothing goes on without it."""


def problem(name: str) -> str | None:
    """Why the part `subsystems.knowledge` names can't be loaded, without opening anything."""
    if name == "off":
        return None
    if name == "builtin":
        if importlib.util.find_spec("swf_knowledge") is None:
            return "subsystems.knowledge: swf-knowledge is not installed. Install it, or say `knowledge: off`"
        return None
    module, _, make = name.partition(":")
    if not (module and make):
        return f"subsystems.knowledge: {name!r} is not builtin, off, or package.module:function"
    try:
        found = getattr(importlib.import_module(module), make, None)
    except Exception as e:  # noqa: BLE001 - somebody else's code
        return f"subsystems.knowledge: {module} can't be loaded ({type(e).__name__}: {e})"
    return None if callable(found) else f"subsystems.knowledge: {module} has no function {make!r}"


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
    module, _, make = name.partition(":")
    p = getattr(importlib.import_module(module), make)(f.spec)
    if not isinstance(p, Knowledge):
        raise KnowledgeUnavailable(f"subsystems.knowledge: what {name} gives does not do what a knowledge part does")
    return p


def _file(con) -> Path | None:
    file = next((r["file"] for r in con.execute("PRAGMA database_list") if r["name"] == "main"), "")
    return Path(file) if file else None


def home(con) -> Path | None:
    """The part's database file, beside this factory's: factory.db -> factory.knowledge.db. None: in memory."""
    file = _file(con)
    return file.with_suffix(".knowledge.db") if file else None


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


# ------------------------------------------------------------------------------------------------ the rows from before

# Parents first. Until version 12 of the factory's database these were in it (knowledge_tables.py).
TABLES = ("kb_docs", "kb_chunks", "kb_spaces", "map_repos", "map_facts", "decisions")


def _rows(con, table: str, cols: list[str]):
    return con.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY rowid")


def _digest(con, table: str, cols: list[str]) -> str:
    h = hashlib.sha256()
    for r in _rows(con, table, cols):
        h.update(repr(tuple(r)).encode())
    return h.hexdigest()


def hand_over(con, kcon, read) -> bool:
    """Move the knowledge that is still in the factory's database to the part's own. True when something moved.

    Under the factory's write lock, so nobody adds a row meanwhile: back up, copy in one transaction that also leaves a
    mark, compare every row, and only then drop the old tables. Stopped at any point, the next start finds either the
    old tables whole and no mark, or the mark, and goes on from there."""
    from swf_knowledge import tables

    if not _has_tables(con):
        return False
    with db.transaction(con):
        if not _has_tables(con):
            return False  # another process did it while this one waited
        cols = {t: [r["name"] for r in con.execute(f"PRAGMA table_info({t})")] for t in TABLES}
        full = any(con.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in TABLES)
        if full:
            if state := _file(con):
                _back_up(state)
            if not db.get_control(kcon, MOVED):
                tables.know(kcon, read)
                with db.transaction(kcon):
                    kcon.execute("PRAGMA defer_foreign_keys = ON")  # a decision may point at a later one
                    for t in TABLES:
                        q = f"INSERT INTO {t} ({', '.join(cols[t])}) VALUES ({', '.join('?' * len(cols[t]))})"
                        kcon.executemany(q, (tuple(r) for r in _rows(con, t, cols[t])))
                    # The numbers of removed documents must not be given out again.
                    q = "SELECT name, seq FROM sqlite_sequence WHERE name IN ('kb_docs', 'kb_chunks')"
                    for r in con.execute(q):
                        kcon.execute("DELETE FROM sqlite_sequence WHERE name = ?", (r["name"],))
                        kcon.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (r["name"], r["seq"]))
                    db.set_control(kcon, MOVED, str(time.time()))
            wrong = [t for t in TABLES if _digest(con, t, cols[t]) != _digest(kcon, t, cols[t])]
            if wrong:
                raise KnowledgeUnavailable(
                    f"the knowledge in the factory's database and in its own differ ({', '.join(wrong)}), so nothing"
                    " was removed. Did an older version of the factory run after the move?"
                )
        for t in reversed(TABLES):
            con.execute(f"DROP TABLE {t}")
    return full


def _has_tables(con) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'kb_docs'").fetchone())


def _back_up(state: Path) -> Path:
    """The factory's whole database as it is, beside it, read back once to be sure."""
    dest = state.parent / "backups" / f"{state.stem}-before-knowledge-moved-{time.strftime('%Y%m%d-%H%M%S')}.db"
    dest.parent.mkdir(parents=True, exist_ok=True)
    a, b = sqlite3.connect(str(state)), sqlite3.connect(str(dest))
    try:
        a.backup(b)
        if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise KnowledgeUnavailable(f"the backup {dest} can't be read back, so nothing was moved")
    finally:
        a.close()
        b.close()
    dest.chmod(0o600)
    return dest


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
    if _has_tables(con):
        knowledge_tables.release(con, project)


def adopt(con, project: str) -> None:
    """The first start made the first project: what was stored before is its. Done when the part is next used."""
    db.set_control(con, ADOPT, project)
