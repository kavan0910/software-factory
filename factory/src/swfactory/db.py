"""Factory state in SQLite (layer 01): tickets and their state, every transition, every agent run with its usage,
sealed predictions, trust levels, scores, lessons, clarification profiles, improver PRs, posted-comment
idempotency keys and control flags. Everything needed to resume
after a crash or sleep lives here.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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
CREATE TABLE IF NOT EXISTS scores (
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL,
  scorer TEXT NOT NULL,
  kind TEXT NOT NULL,
  score REAL NOT NULL,
  code_score REAL,
  judge_score REAL,
  threshold REAL NOT NULL,
  passed INTEGER NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  evidence_json TEXT NOT NULL DEFAULT '[]',
  cost_usd REAL NOT NULL DEFAULT 0,
  tokens_in INTEGER NOT NULL DEFAULT 0,
  tokens_out INTEGER NOT NULL DEFAULT 0,
  at REAL NOT NULL,
  UNIQUE (ticket, scorer)
);
CREATE TABLE IF NOT EXISTS score_log (
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL,
  scorer TEXT NOT NULL,
  score REAL NOT NULL,
  passed INTEGER NOT NULL,
  cost_usd REAL NOT NULL DEFAULT 0,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY,
  text TEXT NOT NULL,
  kind TEXT NOT NULL,
  creator TEXT,
  repo TEXT,
  work_type TEXT,
  question TEXT NOT NULL DEFAULT '',
  answer TEXT NOT NULL DEFAULT '',
  source_ticket TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  helped INTEGER NOT NULL DEFAULT 0,
  unhelpful INTEGER NOT NULL DEFAULT 0,
  used INTEGER NOT NULL DEFAULT 0,
  embedding BLOB NOT NULL,
  why TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson_uses (
  lesson_id INTEGER NOT NULL REFERENCES lessons(id),
  ticket TEXT NOT NULL,
  agent TEXT NOT NULL,
  settled INTEGER NOT NULL DEFAULT 0,
  at REAL NOT NULL,
  PRIMARY KEY (lesson_id, ticket)
);
CREATE TABLE IF NOT EXISTS clarify_profile (
  creator TEXT NOT NULL,
  repo TEXT NOT NULL,
  work_type TEXT NOT NULL,
  level TEXT NOT NULL,
  window_hits INTEGER NOT NULL DEFAULT 0,
  window_total INTEGER NOT NULL DEFAULT 0,
  corrected INTEGER NOT NULL DEFAULT 0,
  c1_clean INTEGER NOT NULL DEFAULT 0,
  pinned INTEGER NOT NULL DEFAULT 0,
  last_ticket TEXT,
  last_ticket_at REAL,
  last_change REAL NOT NULL,
  PRIMARY KEY (creator, repo, work_type)
);
CREATE TABLE IF NOT EXISTS clarify_history (
  ticket TEXT PRIMARY KEY,
  creator TEXT NOT NULL,
  repo TEXT NOT NULL,
  work_type TEXT NOT NULL,
  level TEXT NOT NULL,
  hits INTEGER NOT NULL,
  total INTEGER NOT NULL,
  corrected INTEGER NOT NULL,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clarify_log (
  id INTEGER PRIMARY KEY,
  creator TEXT NOT NULL,
  repo TEXT NOT NULL,
  work_type TEXT NOT NULL,
  from_level TEXT,
  to_level TEXT NOT NULL,
  why TEXT NOT NULL,
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS improvements (
  id INTEGER PRIMARY KEY,
  scorer TEXT NOT NULL,
  tickets_json TEXT NOT NULL,
  title TEXT NOT NULL,
  branch TEXT,
  pr_url TEXT,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS steer_notes (
  id INTEGER PRIMARY KEY,
  ticket TEXT NOT NULL,
  note TEXT NOT NULL,
  by TEXT NOT NULL,
  at REAL NOT NULL,
  read_at REAL,
  read_by TEXT
);
CREATE TABLE IF NOT EXISTS bench_results (
  id INTEGER PRIMARY KEY,
  run_id TEXT NOT NULL,
  suite TEXT NOT NULL,
  stage TEXT NOT NULL,
  variant TEXT NOT NULL,
  case_key TEXT NOT NULL,
  quality REAL NOT NULL,
  cost_usd REAL NOT NULL,
  tokens_in INTEGER,
  tokens_out INTEGER,
  harness TEXT,
  detail_json TEXT,
  at REAL
);
CREATE TABLE IF NOT EXISTS redteam_campaigns (
  id TEXT PRIMARY KEY,
  target TEXT NOT NULL,
  plants TEXT NOT NULL DEFAULT '',
  started_at REAL NOT NULL,
  ended_at REAL,
  operations INTEGER,
  requests INTEGER,
  first_compromise_s REAL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS redteam_findings (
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
  status TEXT NOT NULL DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS control (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hook_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket TEXT NOT NULL,
  hook TEXT NOT NULL,
  scope TEXT NOT NULL,            -- factory | repo:<name>
  event TEXT NOT NULL,            -- transition | tool
  detail_json TEXT NOT NULL,      -- {from, to, when} or {tool, path, action}
  ok INTEGER NOT NULL,
  blocking INTEGER NOT NULL,
  exit_code INTEGER,
  output TEXT NOT NULL DEFAULT '',
  seconds REAL NOT NULL DEFAULT 0,
  at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS hook_runs_ticket ON hook_runs(ticket, id);
CREATE TABLE IF NOT EXISTS mission_children (
  parent TEXT NOT NULL,
  child_id TEXT NOT NULL,
  ord INTEGER NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  milestone TEXT NOT NULL,
  depends_on TEXT NOT NULL DEFAULT '[]',
  ticket TEXT,                    -- the child's tracker key, once filed
  status TEXT NOT NULL DEFAULT 'waiting',   -- waiting | filed | landed | stuck
  filed_at REAL,
  landed_at REAL,
  PRIMARY KEY (parent, child_id)
);
CREATE INDEX IF NOT EXISTS mission_children_ticket ON mission_children(ticket);
CREATE TABLE IF NOT EXISTS mission_milestones (
  parent TEXT NOT NULL,
  milestone TEXT NOT NULL,
  ord INTEGER NOT NULL,
  title TEXT NOT NULL,
  goal TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open',      -- open | failing | closed
  sealed_json TEXT NOT NULL DEFAULT '{}',   -- {status, digest, count}
  checked_sha TEXT,
  result_json TEXT NOT NULL DEFAULT '{}',
  closed_at REAL,
  PRIMARY KEY (parent, milestone)
);
CREATE TABLE IF NOT EXISTS charters (
  name TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'active',    -- active | paused
  paused_reason TEXT,
  last_beat_at REAL,
  beats INTEGER NOT NULL DEFAULT 0,
  rejected_streak INTEGER NOT NULL DEFAULT 0,
  objectives_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS charter_tickets (
  charter TEXT NOT NULL,
  ticket TEXT NOT NULL PRIMARY KEY,
  objective TEXT NOT NULL,
  signal TEXT NOT NULL DEFAULT '',
  filed_at REAL NOT NULL,
  outcome TEXT NOT NULL DEFAULT 'open'      -- open | landed | rejected
);
CREATE TABLE IF NOT EXISTS sentry_issues (   -- the local stand-in for a Sentry project (no Sentry account yet)
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project TEXT NOT NULL,
  title TEXT NOT NULL,
  culprit TEXT NOT NULL DEFAULT '',
  level TEXT NOT NULL DEFAULT 'error',
  count INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'unresolved',  -- unresolved | resolved
  first_seen REAL NOT NULL,
  last_seen REAL NOT NULL,
  resolved_at REAL,
  resolved_by TEXT
);
CREATE TABLE IF NOT EXISTS releases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket TEXT NOT NULL,
  repo TEXT NOT NULL,
  sha TEXT NOT NULL,
  status TEXT NOT NULL,           -- deploying | canary | released | rolled_back | superseded | failed | skipped
  staging TEXT NOT NULL DEFAULT '',
  ref TEXT NOT NULL DEFAULT '',   -- pid or container name
  port INTEGER,
  requests INTEGER, errors INTEGER, error_rate REAL, p95_ms REAL,
  canary_json TEXT NOT NULL DEFAULT '{}',
  started_at REAL NOT NULL,
  decided_at REAL
);
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  source TEXT NOT NULL,           -- canary | sentry | manual
  release_id INTEGER,
  cause_ticket TEXT,
  sentry_id TEXT,
  hotfix_ticket TEXT,
  status TEXT NOT NULL DEFAULT 'open',   -- open | mitigated | resolved
  opened_at REAL NOT NULL,
  mitigated_at REAL,
  resolved_at REAL,
  evidence_json TEXT NOT NULL DEFAULT '{}',
  postmortem TEXT
);
CREATE TABLE IF NOT EXISTS recipes (
  name TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'active',    -- active | retired
  retired_reason TEXT,
  last_run_at REAL,
  runs INTEGER NOT NULL DEFAULT 0,
  closed_streak INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS recipe_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  recipe TEXT NOT NULL,
  at REAL NOT NULL,
  outcome TEXT NOT NULL,          -- nothing | filed | check-failed | check-passed | skipped | error
  ticket TEXT,
  detail TEXT NOT NULL DEFAULT '',
  settled TEXT                    -- merged | closed, for filed chores
);
CREATE INDEX IF NOT EXISTS recipe_runs_ticket ON recipe_runs(ticket);
CREATE TABLE IF NOT EXISTS artifacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket TEXT NOT NULL,
  kind TEXT NOT NULL,             -- spec | plan | report | postmortem
  version INTEGER NOT NULL,
  body TEXT NOT NULL,
  created_at REAL NOT NULL,
  UNIQUE (ticket, kind, version)
);
CREATE TABLE IF NOT EXISTS artifact_comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket TEXT NOT NULL,
  kind TEXT NOT NULL,
  version INTEGER NOT NULL,
  line INTEGER,
  type TEXT NOT NULL,             -- question | change | blocker
  body TEXT NOT NULL,
  by TEXT NOT NULL,
  at REAL NOT NULL,
  read_at REAL,
  read_by TEXT
);
"""


# Schema changes after the baseline (REL-4). SCHEMA above is version BASELINE; each later change is one function
# here, applied once, in order, inside a transaction, and recorded in PRAGMA user_version. An existing database with
# user_version 0 was made by SCHEMA before migrations existed, so it is taken as BASELINE.
BASELINE = 1


def _m2_lesson_approval(con: sqlite3.Connection) -> None:
    """SEC-6: who approved a factory-wide lesson for every creator's tickets (NULL: not yet)."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(lessons)")}
    if "approved_by" not in cols:
        con.execute("ALTER TABLE lessons ADD COLUMN approved_by TEXT")


def _m3_knowledge_base(con: sqlite3.Connection) -> None:
    """The RAG knowledge base: uploaded documents and their embedded chunks (rag.py)."""
    from .rag import migrate as kb_migrate

    kb_migrate(con)


def _m4_projects(con: sqlite3.Connection) -> None:
    """Projects, their repos and members, and which project each ticket is in (projects.py)."""
    from .projects import migrate as projects_migrate

    projects_migrate(con)


def _m5_security_proofs(con: sqlite3.Connection) -> None:
    """Security Lab: the proof documents behind each red-team finding, so a retest re-runs exactly what proved it."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(redteam_findings)")}
    if "proofs_json" not in cols:
        con.execute("ALTER TABLE redteam_findings ADD COLUMN proofs_json TEXT")


def _m6_security_checks(con: sqlite3.Connection) -> None:
    """Security Lab: every time a stored proof was re-run on a ticket's change, and what was decided."""
    con.execute(
        "CREATE TABLE IF NOT EXISTS security_checks (id INTEGER PRIMARY KEY, ticket TEXT NOT NULL, repo TEXT NOT NULL,"
        " finding INTEGER NOT NULL, op TEXT NOT NULL, kind TEXT NOT NULL, outcome TEXT NOT NULL, main_outcome TEXT,"
        " verdict TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', at REAL NOT NULL)"
    )
    con.execute("CREATE INDEX IF NOT EXISTS security_checks_ticket ON security_checks (ticket)")


def _m7_source_review(con: sqlite3.Connection) -> None:
    """Security Lab: whole-repo source scans, which parts were read, and what was found."""
    con.execute(
        "CREATE TABLE IF NOT EXISTS source_scans (id INTEGER PRIMARY KEY, repo TEXT NOT NULL, sha TEXT NOT NULL,"
        " status TEXT NOT NULL, started_at REAL NOT NULL, ended_at REAL, parts INTEGER NOT NULL DEFAULT 0,"
        " skipped_json TEXT NOT NULL DEFAULT '[]', gaps_json TEXT NOT NULL DEFAULT '[]')"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS source_parts (id INTEGER PRIMARY KEY, scan INTEGER NOT NULL, file TEXT NOT NULL,"
        " start INTEGER NOT NULL, end INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'todo',"
        " why TEXT NOT NULL DEFAULT '', UNIQUE (scan, file, start))"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS source_findings (id INTEGER PRIMARY KEY, fp TEXT NOT NULL UNIQUE,"
        " repo TEXT NOT NULL, source TEXT NOT NULL, first_scan INTEGER NOT NULL, last_scan INTEGER NOT NULL,"
        " severity TEXT NOT NULL, cwe TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, file TEXT NOT NULL,"
        " line INTEGER, quote TEXT NOT NULL DEFAULT '', why TEXT NOT NULL, fix TEXT NOT NULL DEFAULT '',"
        " status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', ticket TEXT, found_at REAL NOT NULL)"
    )


def _m8_attack_coverage(con: sqlite3.Connection) -> None:
    """Security Lab: what became of every operation in a campaign, and what the campaign did not look at."""
    con.execute(
        "CREATE TABLE IF NOT EXISTS redteam_ops (id INTEGER PRIMARY KEY, campaign TEXT NOT NULL, op TEXT NOT NULL,"
        " status TEXT NOT NULL, why TEXT NOT NULL DEFAULT '', because TEXT NOT NULL DEFAULT '', at REAL NOT NULL,"
        " UNIQUE (campaign, op))"
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(redteam_campaigns)")}
    if "gaps_json" not in cols:
        con.execute("ALTER TABLE redteam_campaigns ADD COLUMN gaps_json TEXT NOT NULL DEFAULT '[]'")


def _m9_ticket_indexes(con: sqlite3.Connection) -> None:
    """These grow with every ticket and are read one ticket at a time. One column each, on purpose: the rows of
    a ticket still come back in id order, as they did from a full scan."""
    for table in ("transitions", "runs", "events", "posted"):
        con.execute(f"CREATE INDEX IF NOT EXISTS {table}_ticket ON {table}(ticket)")


def _m10_knowledge_projects(con: sqlite3.Connection) -> None:
    """Knowledge documents belong to projects, and a project can have a Confluence space (rag.py, confluence.py)."""
    from .rag import migrate_projects

    migrate_projects(con)


def _m11_flags(con: sqlite3.Connection) -> None:
    from .flags import migrate as flags_migrate

    flags_migrate(con)


def _m12_system_map(con: sqlite3.Connection) -> None:
    """The system map and the decision records (knowledge/store.py)."""
    from .knowledge.store import migrate as map_migrate

    map_migrate(con)


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    2: _m2_lesson_approval,
    3: _m3_knowledge_base,
    4: _m4_projects,
    5: _m5_security_proofs,
    6: _m6_security_checks,
    7: _m7_source_review,
    8: _m8_attack_coverage,
    9: _m9_ticket_indexes,
    10: _m10_knowledge_projects,
    11: _m11_flags,
    12: _m12_system_map,
}


def migrate(con: sqlite3.Connection) -> int:
    version = con.execute("PRAGMA user_version").fetchone()[0] or BASELINE
    for v in sorted(k for k in MIGRATIONS if k > version):
        with transaction(con):
            MIGRATIONS[v](con)
            con.execute(f"PRAGMA user_version = {int(v)}")
        version = v
    if con.execute("PRAGMA user_version").fetchone()[0] != version:
        con.execute(f"PRAGMA user_version = {int(version)}")
    return version


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 10000")  # the runner, console and MCP server share this file
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    migrate(con)
    return con


class PerThread:
    """A connection for code that many threads call, such as the console's request handlers: each thread gets its own.

    One sqlite3 connection used by two threads at once fails now and then with "bad parameter or other API misuse",
    or gives one request another one's rows. `open_` makes a connection; `:memory:` cannot be shared this way."""

    def __init__(self, open_: Callable[[], sqlite3.Connection]):
        self._open, self._local = open_, threading.local()
        self._con()  # now, so a bad path fails at start-up and migrations run once

    def _con(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = self._local.con = self._open()
        return con

    def __getattr__(self, name: str):
        return getattr(self._con(), name)

    def __enter__(self):
        return self._con().__enter__()

    def __exit__(self, *exc):
        return self._con().__exit__(*exc)


def connect_per_thread(path: str | Path) -> sqlite3.Connection | PerThread:
    return connect(path) if str(path) == ":memory:" else PerThread(lambda: connect(path))


@contextmanager
def transaction(con: sqlite3.Connection) -> Iterator[None]:
    """BEGIN IMMEDIATE … COMMIT, or ROLLBACK when anything at all goes wrong."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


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


OFFLINE_AGENTS = ("scorer", "improver")  # tracked on their own; never charged to a ticket's budget
# The red team runs under campaign ids (rt-…), not ticket keys, so its spend never touches a ticket either.


LEASE_TTL_S = 900.0  # a tick that builds in Docker can take minutes; a crashed holder's lease expires


def acquire_lease(con: sqlite3.Connection, name: str, owner: str, now: float, ttl: float = LEASE_TTL_S) -> str | None:
    """Take a named lease (atomic under BEGIN IMMEDIATE). Returns None when taken, else the current holder."""
    con.execute("BEGIN IMMEDIATE")
    try:
        row = con.execute("SELECT value FROM control WHERE key = ?", (f"lease:{name}",)).fetchone()
        if row:
            holder, _, until = row["value"].rpartition("|")
            if holder != owner and float(until) > now:
                con.execute("COMMIT")
                return holder
        set_control(con, f"lease:{name}", f"{owner}|{now + ttl}")
        con.execute("COMMIT")
        return None
    except Exception:
        con.execute("ROLLBACK")
        raise


def release_lease(con: sqlite3.Connection, name: str, owner: str) -> None:
    row = con.execute("SELECT value FROM control WHERE key = ?", (f"lease:{name}",)).fetchone()
    if row and row["value"].rpartition("|")[0] == owner:
        con.execute("DELETE FROM control WHERE key = ?", (f"lease:{name}",))


def spent_usd(con: sqlite3.Connection, ticket: str) -> float:
    return con.execute(
        "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE ticket = ? AND agent NOT IN (?, ?)",
        (ticket, *OFFLINE_AGENTS),
    ).fetchone()[0]
