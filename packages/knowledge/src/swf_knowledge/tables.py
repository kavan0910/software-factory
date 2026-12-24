"""The knowledge part's own database. Nobody else reads it: a factory asks part.py.

`projects`, `project_repos` and `repos` are a copy of what the owner of the projects last said (`know`). They are here
so that a document, a space or a decision can never outlive its project, whoever forgets to say so."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable
from pathlib import Path

from swf_base.sqlite import TABLES, PerThread, get_control, set_control, share, transaction
from swf_records.parts import Project, Repo

VERSION = 1
KNOWN = "projects"  # the control key: a fingerprint of the projects and repos as last copied

SCHEMA = """
CREATE TABLE projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  born REAL NOT NULL DEFAULT 0
);
CREATE TABLE project_repos (
  project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  repo TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (project, repo)
);
CREATE TABLE repos (name TEXT PRIMARY KEY, url TEXT NOT NULL, branch TEXT NOT NULL DEFAULT 'main');

-- AUTOINCREMENT: a removed document's number is never given to another project's document, so an old page or a slow
-- reindex can't act on the wrong one.
CREATE TABLE kb_docs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project TEXT REFERENCES projects(id) ON DELETE SET NULL, -- NULL and not shared: unassigned, served to nobody
  shared INTEGER NOT NULL DEFAULT 0,                       -- 1: an admin gave it to every project
  source TEXT NOT NULL DEFAULT 'upload',                   -- upload | confluence
  external_id TEXT NOT NULL DEFAULT '',                    -- the wiki page's id
  version INTEGER NOT NULL DEFAULT 0,                      -- the wiki page's version when it was read
  url TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',                           -- why a wiki page has no passages
  name TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  chars INTEGER NOT NULL,
  chunks INTEGER NOT NULL,
  embedder TEXT NOT NULL,
  masked_json TEXT NOT NULL DEFAULT '{}',
  uploaded_by TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL
);
CREATE TABLE kb_chunks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc INTEGER NOT NULL REFERENCES kb_docs(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  heading TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  vec BLOB NOT NULL
);
CREATE INDEX kb_chunks_doc ON kb_chunks(doc);
CREATE INDEX kb_docs_project ON kb_docs(project);
-- The same text once per project; two wiki pages may say the same thing and are still two pages.
CREATE UNIQUE INDEX kb_docs_text ON kb_docs(project, sha256) WHERE source = 'upload';
CREATE UNIQUE INDEX kb_docs_page ON kb_docs(project, source, external_id) WHERE source != 'upload';
CREATE TABLE kb_spaces (
  project TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
  space TEXT NOT NULL,                      -- the Confluence space key
  added_by TEXT NOT NULL DEFAULT '',
  tried_at REAL,                            -- when a sync last started
  synced_at REAL,                           -- when one last read the whole space
  next_at REAL NOT NULL DEFAULT 0,          -- not before this
  status TEXT NOT NULL DEFAULT 'never',     -- never | running | ok | partial | error
  detail TEXT NOT NULL DEFAULT '',
  counts_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE map_repos (
  repo TEXT PRIMARY KEY,
  sha TEXT,
  version INTEGER NOT NULL DEFAULT 0,
  checked_at REAL NOT NULL DEFAULT 0,
  scanned_at REAL,
  error TEXT NOT NULL DEFAULT '',
  about_json TEXT NOT NULL DEFAULT '{}',
  files_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE map_facts (
  id INTEGER PRIMARY KEY,
  repo TEXT NOT NULL REFERENCES map_repos(repo) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('route', 'call')),
  source TEXT NOT NULL CHECK (source IN ('detected', 'declared')),
  sha TEXT NOT NULL,
  method TEXT NOT NULL,
  path TEXT NOT NULL,
  file TEXT NOT NULL DEFAULT '',
  line INTEGER NOT NULL DEFAULT 0,
  data_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX map_facts_repo ON map_facts(repo, kind);
CREATE TABLE decisions (
  id INTEGER PRIMARY KEY,
  project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  repo TEXT,
  title TEXT NOT NULL,
  context TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'active', 'superseded', 'retired')),
  temporary INTEGER NOT NULL DEFAULT 0,
  target TEXT NOT NULL DEFAULT '',
  review_by TEXT,
  review_when TEXT NOT NULL DEFAULT '',
  paths_json TEXT NOT NULL DEFAULT '[]',
  supersedes INTEGER REFERENCES decisions(id),
  proposed_by TEXT NOT NULL,
  proposed_at REAL NOT NULL,
  decided_by TEXT,
  decided_at REAL,
  closed_by TEXT,
  closed_at REAL,
  closed_why TEXT NOT NULL DEFAULT ''
);
CREATE INDEX decisions_project ON decisions(project, status);
"""


def migrate(con: sqlite3.Connection) -> None:
    if con.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
        return
    with transaction(con):
        if con.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
            return  # another process made them while this one waited
        for statement in (*TABLES, *SCHEMA.split(";\n")):
            if statement.strip():
                con.execute(statement)
        con.execute(f"PRAGMA user_version = {VERSION}")


def connect(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    share(con)  # the runner, the console, a sync and MCP servers use this file
    con.execute("PRAGMA foreign_keys=ON")
    migrate(con)
    return con


def connect_per_thread(path: str | Path) -> sqlite3.Connection | PerThread:
    return connect(path) if str(path) == ":memory:" else PerThread(lambda: connect(path))


# ------------------------------------------------------------------------------------------------ whose is it


def repos_of(con: sqlite3.Connection, project: str | None) -> list[str]:
    rows = con.execute("SELECT repo FROM project_repos WHERE project = ? ORDER BY position", (project,))
    return [r["repo"] for r in rows]


def _print(projects: list[Project], repos: list[Repo]) -> str:
    said = [[(p.id, p.name, p.born, list(p.repos)) for p in projects], [(r.name, r.url, r.branch) for r in repos]]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


def know(con: sqlite3.Connection, read: Callable[[], tuple[Iterable[Project], Iterable[Repo]]]) -> bool:
    """Copy the projects and repos there are now. True when something changed.

    A project that is gone, or whose id another one has taken, gives up what it had: its uploads belong to nobody until
    a person says otherwise, its wiki pages go because nothing would keep them up to date, and its decisions go with it.

    `read` is asked again once this database is locked: two processes that both noticed a change must not put the older
    answer over the newer one."""
    projects, repos = map(list, read())
    if get_control(con, KNOWN) == _print(projects, repos):
        return False
    with transaction(con):
        projects, repos = map(list, read())
        born = {p.id: p.born for p in projects}
        for r in con.execute("SELECT id, born FROM projects").fetchall():
            if born.get(r["id"]) != r["born"]:
                con.execute("DELETE FROM kb_docs WHERE project = ? AND source != 'upload'", (r["id"],))
                con.execute("DELETE FROM projects WHERE id = ?", (r["id"],))
        con.executemany(
            "INSERT INTO projects (id, name, born) VALUES (?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET name = excluded.name",
            [(p.id, p.name, p.born) for p in projects],
        )
        con.execute("DELETE FROM project_repos")
        con.executemany(
            "INSERT OR IGNORE INTO project_repos (project, repo, position) VALUES (?, ?, ?)",
            [(p.id, r, i) for p in projects for i, r in enumerate(p.repos)],
        )
        con.execute("DELETE FROM repos")
        con.executemany(
            "INSERT INTO repos (name, url, branch) VALUES (?, ?, ?)", [(r.name, r.url, r.branch) for r in repos]
        )
        set_control(con, KNOWN, _print(projects, repos))
    return True


def adopt(con: sqlite3.Connection, project: str) -> None:
    """The first project of all was just made: every document that was here before there were any is its."""
    con.execute("UPDATE kb_docs SET project = ? WHERE project IS NULL", (project,))
