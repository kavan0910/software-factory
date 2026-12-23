"""The tables of the system map and the decision records (migration 12).

Facts are stored per repo and never per project: which project may see one is decided when it is read, because a repo
can move between projects."""

from __future__ import annotations

import sqlite3

DDL = """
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


def migrate(con: sqlite3.Connection) -> None:
    for statement in DDL.split(";"):  # one by one: executescript would commit the migration's transaction
        if statement.strip():
            con.execute(statement)
