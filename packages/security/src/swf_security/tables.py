"""The security part's own database. It holds working attacks, so the file is for its owner's eyes only."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from swf_base.sqlite import TABLES, PerThread, share, transaction

VERSION = 1

SCHEMA = """
CREATE TABLE redteam_campaigns (
  id TEXT PRIMARY KEY,
  target TEXT NOT NULL,                     -- the repo
  plants TEXT NOT NULL DEFAULT '',          -- a drill: the flaws that were put in on purpose
  started_at REAL NOT NULL,
  ended_at REAL,
  operations INTEGER,
  requests INTEGER,
  first_compromise_s REAL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  gaps_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE redteam_findings (
  id INTEGER PRIMARY KEY,
  campaign TEXT NOT NULL,
  title TEXT NOT NULL,
  severity TEXT NOT NULL,
  cwe TEXT NOT NULL DEFAULT '',
  impact TEXT NOT NULL,
  ops_json TEXT NOT NULL,
  chain_dir TEXT NOT NULL,
  verified INTEGER NOT NULL DEFAULT 0,
  control_clean INTEGER,
  ticket TEXT,
  found_at REAL NOT NULL,
  filed_at REAL,
  fixed_at REAL,
  status TEXT NOT NULL DEFAULT 'open',
  proofs_json TEXT,                         -- what a retest runs again
  still_works INTEGER,                      -- the last retest: 1, 0, or NULL when it could not tell
  checked_at REAL
);
CREATE TABLE redteam_ops (
  id INTEGER PRIMARY KEY,
  campaign TEXT NOT NULL,
  op TEXT NOT NULL,
  status TEXT NOT NULL,
  why TEXT NOT NULL DEFAULT '',
  because TEXT NOT NULL DEFAULT '',
  at REAL NOT NULL,
  UNIQUE (campaign, op)
);
CREATE TABLE security_checks (              -- each attack that was run on a change, and what was decided
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL,
  repo TEXT NOT NULL,
  finding INTEGER NOT NULL,
  op TEXT NOT NULL,
  kind TEXT NOT NULL,
  outcome TEXT NOT NULL,
  main_outcome TEXT,
  verdict TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  at REAL NOT NULL
);
CREATE INDEX security_checks_ticket ON security_checks (ticket);
CREATE TABLE source_scans (
  id INTEGER PRIMARY KEY,
  repo TEXT NOT NULL,
  sha TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at REAL NOT NULL,
  ended_at REAL,
  parts INTEGER NOT NULL DEFAULT 0,
  skipped_json TEXT NOT NULL DEFAULT '[]',
  gaps_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE source_parts (
  id INTEGER PRIMARY KEY,
  scan INTEGER NOT NULL,
  file TEXT NOT NULL,
  start INTEGER NOT NULL,
  end INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'todo',
  why TEXT NOT NULL DEFAULT '',
  UNIQUE (scan, file, start)
);
CREATE TABLE source_findings (
  id INTEGER PRIMARY KEY,
  fp TEXT NOT NULL UNIQUE,
  repo TEXT NOT NULL,
  source TEXT NOT NULL,
  first_scan INTEGER NOT NULL,
  last_scan INTEGER NOT NULL,
  severity TEXT NOT NULL,
  cwe TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  file TEXT NOT NULL,
  line INTEGER,
  quote TEXT NOT NULL DEFAULT '',
  why TEXT NOT NULL,
  fix TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  ticket TEXT,
  found_at REAL NOT NULL
);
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
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))  # SQLite gives its -wal and -shm the same mode
        os.chmod(path, 0o600)
    con = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    share(con)
    con.execute("PRAGMA foreign_keys=ON")
    migrate(con)
    return con


def connect_per_thread(path: str | Path) -> sqlite3.Connection | PerThread:
    return connect(path) if str(path) == ":memory:" else PerThread(lambda: connect(path))
