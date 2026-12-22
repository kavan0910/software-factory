"""LocalTracker: a built-in stand-in for Jira with the same concepts (projects, issue types, assignee, status,
comments with @mentions), stored in its own SQLite file. It lets the whole factory run and be tested before a Jira
site exists; switching to Jira is a config change (tracker.kind: jira).

Operators and demo scripts drive it through `factory tracker ...` (create, comment, show, list).
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from .. import db
from .base import Comment, Issue

SCHEMA = """
CREATE TABLE IF NOT EXISTS issues (
  key TEXT PRIMARY KEY,
  project TEXT NOT NULL,
  num INTEGER NOT NULL,
  issue_type TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  reporter TEXT NOT NULL,
  assignee TEXT,
  status TEXT NOT NULL DEFAULT 'To Do',
  updated REAL NOT NULL,
  created REAL
);
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY,
  issue TEXT NOT NULL REFERENCES issues(key),
  author TEXT NOT NULL,
  body TEXT NOT NULL,
  mention TEXT,
  created REAL NOT NULL
);
"""


class LocalTracker:
    def __init__(self, path: str | Path, bot: str, clock=time.time):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)

        def open_() -> sqlite3.Connection:
            con = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA busy_timeout = 10000")
            return con

        self.con = open_() if str(path) == ":memory:" else db.PerThread(open_)  # the console calls it from many threads
        self.con.executescript(SCHEMA)
        cols = {r[1] for r in self.con.execute("PRAGMA table_info(issues)")}
        if "created" not in cols:  # trackers made before Phase 3
            self.con.execute("ALTER TABLE issues ADD COLUMN created REAL")
        if "priority" not in cols:  # before Phase 7 (the red team files Critical bugs)
            self.con.execute("ALTER TABLE issues ADD COLUMN priority TEXT NOT NULL DEFAULT ''")
        self.bot = bot
        self.clock = clock

    # ---- operator / demo side ----

    def create(
        self,
        project: str,
        title: str,
        description: str,
        reporter: str,
        issue_type: str = "Story",
        assignee: str | None = None,
        priority: str = "",
    ) -> Issue:
        num = self.con.execute("SELECT COALESCE(MAX(num), 0) + 1 FROM issues WHERE project = ?", (project,)).fetchone()[
            0
        ]
        key = f"{project}-{num}"
        self.con.execute(
            "INSERT INTO issues (key, project, num, issue_type, title, description, reporter, assignee, updated,"
            " created, priority) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                key,
                project,
                num,
                issue_type,
                title,
                description,
                reporter,
                assignee,
                self.clock(),
                self.clock(),
                priority,
            ),
        )
        return self.get_issue(key)

    def assign(self, key: str, assignee: str | None) -> None:
        self._touch(key, assignee=assignee)

    def all_issues(self) -> list[Issue]:
        return [self._issue(r) for r in self.con.execute("SELECT * FROM issues ORDER BY project, num")]

    # ---- Tracker protocol ----

    def search_assigned(self, projects: list[str], issue_types: list[str]) -> list[Issue]:
        q_p = ",".join("?" * len(projects))
        q_t = ",".join("?" * len(issue_types))
        rows = self.con.execute(
            f"SELECT * FROM issues WHERE assignee = ? AND project IN ({q_p}) AND issue_type IN ({q_t}) ORDER BY num",
            (self.bot, *projects, *issue_types),
        )
        return [self._issue(r) for r in rows]

    def get_issue(self, key: str) -> Issue:
        row = self.con.execute("SELECT * FROM issues WHERE key = ?", (key,)).fetchone()
        if row is None:
            raise KeyError(f"no issue {key}")
        return self._issue(row)

    def comments(self, key: str, after_id: str | None = None) -> list[Comment]:
        rows = self.con.execute(
            "SELECT * FROM comments WHERE issue = ? AND id > ? ORDER BY id", (key, int(after_id or 0))
        )
        return [
            Comment(
                str(r["id"]), r["issue"], r["author"], r["body"], r["created"], (r["mention"],) if r["mention"] else ()
            )
            for r in rows
        ]

    def add_comment(self, key: str, body: str, mention: str | None = None, author: str | None = None) -> Comment:
        self.get_issue(key)
        text = f"@{mention} {body}" if mention else body
        cur = self.con.execute(
            "INSERT INTO comments (issue, author, body, mention, created) VALUES (?, ?, ?, ?, ?)",
            (key, author or self.bot, text, mention, self.clock()),
        )
        self._touch(key)
        return self.comments(key, str(cur.lastrowid - 1))[0]

    def set_status(self, key: str, status: str) -> None:
        self._touch(key, status=status)

    def linked_bugs(self, key: str, since: float) -> list[Issue]:
        """Bug tickets created after `since` that mention this ticket (the monitor's second signal)."""
        rows = self.con.execute(
            "SELECT * FROM issues WHERE issue_type = 'Bug' AND key != ? AND COALESCE(created, updated) >= ?"
            " AND (title LIKE ? OR description LIKE ?) ORDER BY num",
            (key, since, f"%{key}%", f"%{key}%"),
        )
        return [self._issue(r) for r in rows]

    # ---- helpers ----

    def _touch(self, key: str, **fields) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        args = [*fields.values(), self.clock(), key]
        self.con.execute(f"UPDATE issues SET {sets + ', ' if sets else ''}updated = ? WHERE key = ?", args)

    @staticmethod
    def _issue(r: sqlite3.Row) -> Issue:
        return Issue(
            r["key"],
            r["project"],
            r["issue_type"],
            r["title"],
            r["description"],
            r["reporter"],
            r["assignee"],
            r["status"],
            r["updated"],
            r["priority"],
        )
