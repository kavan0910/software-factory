"""The knowledge tables as the factory's own migrations 3, 10 and 12 made them. Frozen: a migration must keep doing
what it did when it was written, whatever the knowledge code becomes, and even when that code is not installed."""

from __future__ import annotations

import sqlite3


def migrate(con: sqlite3.Connection) -> None:
    """Migration 3: the tables as they first were, with no projects. On a newer database it does nothing."""
    # Individual statements, not executescript(): that would COMMIT the migration's open transaction (db.migrate).
    con.execute(
        "CREATE TABLE IF NOT EXISTS kb_docs (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,"
        " chars INTEGER NOT NULL, chunks INTEGER NOT NULL, embedder TEXT NOT NULL,"
        " masked_json TEXT NOT NULL DEFAULT '{}', uploaded_by TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS kb_chunks (id INTEGER PRIMARY KEY, doc INTEGER NOT NULL REFERENCES kb_docs(id),"
        " ord INTEGER NOT NULL, heading TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, vec BLOB NOT NULL)"
    )
    con.execute("CREATE INDEX IF NOT EXISTS kb_chunks_doc ON kb_chunks(doc)")


# Migration 10. AUTOINCREMENT: a removed document's number is never given to another project's document, so an old page
# or a slow reindex can't act on the wrong one.
_DOCS = """CREATE TABLE kb_docs_new (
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
)"""
_CHUNKS = """CREATE TABLE kb_chunks_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc INTEGER NOT NULL REFERENCES kb_docs_new(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  heading TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  vec BLOB NOT NULL
)"""
_SPACES = """CREATE TABLE IF NOT EXISTS kb_spaces (
  project TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
  space TEXT NOT NULL,                      -- the Confluence space key
  added_by TEXT NOT NULL DEFAULT '',
  tried_at REAL,                            -- when a sync last started
  synced_at REAL,                           -- when one last read the whole space
  next_at REAL NOT NULL DEFAULT 0,          -- not before this
  status TEXT NOT NULL DEFAULT 'never',     -- never | running | ok | partial | error
  detail TEXT NOT NULL DEFAULT '',
  counts_json TEXT NOT NULL DEFAULT '{}'
)"""


def migrate_projects(con: sqlite3.Connection) -> None:
    """Migration 10: documents belong to projects. What was there goes to the only project, if there is exactly one;
    otherwise nobody can tell whose it is, so it is unassigned until an admin says. (With no project at all, the first
    start makes a `default` one and `projects.seed_default` puts them there, like the tickets.)

    The old table says the same text may exist once in the whole factory. SQLite can't drop that rule, so both tables
    are rebuilt. The transaction is already open, where foreign keys can't be switched off: the passages are moved
    first, so nothing points at the old documents when they go."""
    migrate(con)
    con.execute(_SPACES)
    if "project" not in {r[1] for r in con.execute("PRAGMA table_info(kb_docs)")}:
        old = "id, name, sha256, chars, chunks, embedder, masked_json, uploaded_by, created_at"
        owners = [r[0] for r in con.execute("SELECT id FROM projects LIMIT 2")]
        con.execute(_DOCS)
        con.execute(
            f"INSERT INTO kb_docs_new (project, {old}) SELECT ?, {old} FROM kb_docs",
            (owners[0] if len(owners) == 1 else None,),
        )
        con.execute(_CHUNKS)
        cols = "id, doc, ord, heading, text, vec"
        con.execute(f"INSERT INTO kb_chunks_new ({cols}) SELECT {cols} FROM kb_chunks")
        con.execute("DROP TABLE kb_chunks")
        con.execute("DROP TABLE kb_docs")
        con.execute("ALTER TABLE kb_docs_new RENAME TO kb_docs")  # the new passages follow the new name
        con.execute("ALTER TABLE kb_chunks_new RENAME TO kb_chunks")
    con.execute("CREATE INDEX IF NOT EXISTS kb_chunks_doc ON kb_chunks(doc)")
    con.execute("CREATE INDEX IF NOT EXISTS kb_docs_project ON kb_docs(project)")
    # The same text once per project; two wiki pages may say the same thing and are still two pages.
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS kb_docs_text ON kb_docs(project, sha256) WHERE source = 'upload'")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS kb_docs_page ON kb_docs(project, source, external_id)"
        " WHERE source != 'upload'"
    )


# Migration 12: the system map and the decision records. Facts are stored per repo and never per project: which project
# may see one is decided when it is read, because a repo can move between projects.
MAP = """
CREATE TABLE IF NOT EXISTS map_repos (
  repo TEXT PRIMARY KEY,
  sha TEXT,
  version INTEGER NOT NULL DEFAULT 0,
  checked_at REAL NOT NULL DEFAULT 0,
  scanned_at REAL,
  error TEXT NOT NULL DEFAULT '',
  about_json TEXT NOT NULL DEFAULT '{}',
  files_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS map_facts (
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
CREATE INDEX IF NOT EXISTS map_facts_repo ON map_facts(repo, kind);
CREATE TABLE IF NOT EXISTS decisions (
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
CREATE INDEX IF NOT EXISTS decisions_project ON decisions(project, status);
"""


def migrate_map(con: sqlite3.Connection) -> None:
    for statement in MAP.split(";"):  # one by one: executescript would commit the migration's transaction
        if statement.strip():
            con.execute(statement)


def release(con: sqlite3.Connection, project: str) -> None:
    """The project is about to be deleted. Its uploads become unassigned (the foreign key does that): a new project of
    the same name must not inherit them. Its wiki pages go: nothing would keep them up to date."""
    con.execute("DELETE FROM kb_docs WHERE project = ? AND source != 'upload'", (project,))
