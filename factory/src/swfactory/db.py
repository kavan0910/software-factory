"""Factory state in SQLite (layer 01): tickets and their state, every transition, every agent run with its usage,
sealed predictions, trust levels, posted-comment idempotency keys and control flags. Everything needed to resume
after a crash or sleep lives here.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
  key TEXT PRIMARY KEY,
  repo TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  creator TEXT NOT NULL,
  issue_type TEXT NOT NULL DEFAULT 'Task',
  state TEXT NOT NULL,
  state_since REAL NOT NULL,
  round INTEGER NOT NULL DEFAULT 0,
  work_type TEXT,
  size TEXT,
  spec_json TEXT,
  plan_json TEXT,
  last_comment_id TEXT,
  reminded_at REAL,
  paused INTEGER NOT NULL DEFAULT 0,
  flags_json TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS transitions (
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL REFERENCES tickets(key),
  from_state TEXT,
  to_state TEXT NOT NULL,
  why TEXT NOT NULL DEFAULT '',
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL,
  agent TEXT NOT NULL,
  stage TEXT NOT NULL,
  attempt INTEGER NOT NULL,
  harness TEXT NOT NULL,
  model TEXT NOT NULL,
  tokens_in INTEGER NOT NULL DEFAULT 0,
  tokens_out INTEGER NOT NULL DEFAULT 0,
  tokens_cached INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  duration_s REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  path TEXT NOT NULL,
  started_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS predictions (
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL,
  round INTEGER NOT NULL,
  qno INTEGER NOT NULL,
  agent TEXT NOT NULL,
  question TEXT NOT NULL,
  predicted TEXT NOT NULL,
  confidence REAL NOT NULL,
  sealed_hash TEXT NOT NULL,
  sealed_at REAL NOT NULL,
  posted_at REAL,
  leading INTEGER NOT NULL DEFAULT 0,
  actual TEXT,
  matched INTEGER,
  UNIQUE (ticket, round, qno)
);
CREATE TABLE IF NOT EXISTS trust (
  user TEXT NOT NULL,
  repo TEXT NOT NULL,
  level TEXT NOT NULL,
  streak INTEGER NOT NULL DEFAULT 0,
  l1_tickets INTEGER NOT NULL DEFAULT 0,
  last_change REAL NOT NULL,
  PRIMARY KEY (user, repo)
);
CREATE TABLE IF NOT EXISTS trust_log (
  id INTEGER PRIMARY KEY,
  user TEXT NOT NULL,
  repo TEXT NOT NULL,
  from_level TEXT,
  to_level TEXT NOT NULL,
  why TEXT NOT NULL,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS posted (
  idem_key TEXT PRIMARY KEY,
  ticket TEXT NOT NULL,
  comment_id TEXT,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  ticket TEXT,
  kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '{}',
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS control (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    return con


def event(con: sqlite3.Connection, ticket: str | None, kind: str, at: float, **detail) -> None:
    con.execute(
        "INSERT INTO events (ticket, kind, detail, at) VALUES (?, ?, ?, ?)",
        (ticket, kind, json.dumps(detail, default=str), at),
    )


def get_control(con: sqlite3.Connection, key: str, default: str = "") -> str:
    row = con.execute("SELECT value FROM control WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_control(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO control (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def spent_usd(con: sqlite3.Connection, ticket: str) -> float:
    return con.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE ticket = ?", (ticket,)).fetchone()[0]
