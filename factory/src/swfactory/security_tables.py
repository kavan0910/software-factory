"""The red team's tables as the factory's first version made them. Frozen, like knowledge_tables.py: a migration must
keep doing what it did when it was written. They were in db.SCHEMA, which runs at every start and would make them again
after the security part has taken its rows away."""

from __future__ import annotations

import sqlite3


def migrate(con: sqlite3.Connection) -> None:
    con.execute(
        "CREATE TABLE IF NOT EXISTS redteam_campaigns (id TEXT PRIMARY KEY, target TEXT NOT NULL,"
        " plants TEXT NOT NULL DEFAULT '', started_at REAL NOT NULL, ended_at REAL, operations INTEGER,"
        " requests INTEGER, first_compromise_s REAL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '')"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS redteam_findings (id INTEGER PRIMARY KEY, campaign TEXT NOT NULL,"
        " title TEXT NOT NULL, severity TEXT NOT NULL, cwe TEXT NOT NULL DEFAULT '', impact TEXT NOT NULL,"
        " ops_json TEXT NOT NULL, chain_dir TEXT NOT NULL, verified INTEGER NOT NULL DEFAULT 0,"
        " control_clean INTEGER, ticket TEXT, found_at REAL NOT NULL, filed_at REAL, fixed_at REAL,"
        " status TEXT NOT NULL DEFAULT 'open')"
    )
