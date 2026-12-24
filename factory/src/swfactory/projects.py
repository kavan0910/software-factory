"""Projects: which repos a piece of work may touch, and who may see and change it.

A project groups repos and people. Every ticket belongs to one project (by its tracker key, "PAY-12" -> the project
that owns "PAY"), and each person has a role in each project they are attached to:

  viewer    reads the project's tickets, runs and artifacts
  operator  also starts tickets, steers, answers, pauses and resumes them
  manager   also edits the project and manages who is in it

An admin (the account role) sees and manages every project, repo and member. A non-admin sees only the projects they
belong to, and a ticket in any other project does not exist for them: it answers 404, never 403, so ticket keys
cannot be probed. Whole-factory controls (API keys, integrations, pausing the line) are not project data and stay with
the account roles `admin` and `manager`. The knowledge base is project data too: members read and search their
project's documents, its managers add and remove them, and only an admin shares one with every project.

`ticket_repos` says which repos a ticket may change. It is many-to-many already; the pipeline still works on the
ticket's primary repo (`tickets.repo`) until it can run one ticket across several.

Repos themselves are declared in factory.yaml (hooks and formatters stay there). A repo added from the console is kept
in `extra_repos` and merged into the loaded config by `apply_repos`, the same way integrations overlay theirs.

Standard library only; the tables come from migration 4, so an existing state database just works.
"""

from __future__ import annotations

import ipaddress
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from . import auth, db, knowledge_part

if TYPE_CHECKING:
    from .config import Factory, FactorySpec

PROJECT_ROLES = ("manager", "operator", "viewer")
RANK = {"viewer": 1, "operator": 2, "manager": 3}
DEFAULT_ID = "default"

_KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,59}$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")


class ProjectError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


DDL = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  tracker_keys TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS project_repos (
  project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  repo TEXT NOT NULL,
  position INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (project, repo)
);
CREATE TABLE IF NOT EXISTS project_members (
  project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('manager','operator','viewer')),
  added_at REAL NOT NULL,
  PRIMARY KEY (project, user_id)
);
CREATE INDEX IF NOT EXISTS project_members_user ON project_members(user_id);
CREATE TABLE IF NOT EXISTS ticket_repos (
  ticket TEXT NOT NULL REFERENCES tickets(key) ON DELETE CASCADE,
  repo TEXT NOT NULL,
  PRIMARY KEY (ticket, repo)
);
CREATE TABLE IF NOT EXISTS extra_repos (
  name TEXT PRIMARY KEY,
  url TEXT NOT NULL,
  default_branch TEXT NOT NULL DEFAULT 'main',
  profile TEXT NOT NULL DEFAULT '.factory/profile.yaml',
  added_at REAL NOT NULL
);
"""


def migrate(con: sqlite3.Connection) -> None:
    """Migration 4: the tables, and the column that says which project a ticket is in (NULL: admins only)."""
    for statement in DDL.split(";"):  # one by one: executescript would commit the migration's transaction
        if statement.strip():
            con.execute(statement)
    if "project" not in {r[1] for r in con.execute("PRAGMA table_info(tickets)")}:
        con.execute("ALTER TABLE tickets ADD COLUMN project TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS tickets_project ON tickets(project)")


# ------------------------------------------------------------------------------------------------ the default project


def seed_default(con: sqlite3.Connection, spec: FactorySpec) -> bool:
    """On the first start after the upgrade: one `default` project holding every repo, every tracker key and every
    existing ticket, with each existing non-admin account in it at the role they had. Nothing disappears, nobody gains
    anything. Runs once (and never again, so deleting the default project sticks)."""
    if con.execute("SELECT 1 FROM control WHERE key = 'projects:seeded'").fetchone():
        return False
    auth.ensure(con)  # project_members points at users
    now = time.time()
    with db.transaction(con):
        if not con.execute("SELECT 1 FROM projects LIMIT 1").fetchone():
            con.execute(
                "INSERT INTO projects (id, name, description, tracker_keys, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    DEFAULT_ID,
                    "Default",
                    "Everything that existed before projects.",
                    ",".join(spec.tracker.projects),
                    now,
                ),
            )
            for i, repo in enumerate(spec.repos):
                con.execute(
                    "INSERT INTO project_repos (project, repo, position) VALUES (?, ?, ?)", (DEFAULT_ID, repo, i)
                )
            con.execute("UPDATE tickets SET project = ? WHERE project IS NULL", (DEFAULT_ID,))
            knowledge_part.adopt(con, DEFAULT_ID)
            con.execute(
                "INSERT OR IGNORE INTO ticket_repos (ticket, repo) SELECT key, repo FROM tickets",
            )
            con.execute(
                "INSERT INTO project_members (project, user_id, role, added_at)"
                " SELECT ?, id, role, ? FROM users WHERE role != 'admin' AND disabled_at IS NULL",
                (DEFAULT_ID, now),
            )
        con.execute(
            "INSERT OR REPLACE INTO control (key, value) VALUES ('projects:seeded', '1')",
        )
    return True


# ------------------------------------------------------------------------------------------------ who may do what


@dataclass
class Access:
    """What one person may reach. `everything`: an admin, or open local mode (no accounts yet)."""

    everything: bool = False
    roles: dict[str, str] = field(default_factory=dict)  # project id -> role

    def role(self, project: str | None) -> str | None:
        if self.everything:
            return "manager"
        return self.roles.get(project) if project else None

    def allows(self, project: str | None, need: str) -> bool:
        have = self.role(project)
        return have is not None and RANK[have] >= RANK[need]

    @property
    def can_write_anywhere(self) -> bool:
        return self.everything or any(RANK[r] >= RANK["operator"] for r in self.roles.values())

    @property
    def project_ids(self) -> set[str]:
        return set(self.roles)


def access_for(con: sqlite3.Connection, user: dict | None, *, open_mode: bool = False) -> Access:
    if user is None:
        return Access(everything=open_mode)
    if user["role"] == "admin":
        return Access(everything=True)
    rows = con.execute("SELECT project, role FROM project_members WHERE user_id = ?", (user["id"],)).fetchall()
    return Access(roles={r["project"]: r["role"] for r in rows})


def ticket_project(con: sqlite3.Connection, key: str) -> str | None:
    r = con.execute("SELECT project FROM tickets WHERE key = ?", (key,)).fetchone()
    return r["project"] if r else None


def require_ticket(con: sqlite3.Connection, access: Access, key: str, need: str) -> None:
    """404 when the ticket is missing or in a project the person is not in (the same answer for both, so keys cannot
    be probed); 403 only when they can see it but not change it."""
    r = con.execute("SELECT project FROM tickets WHERE key = ?", (key,)).fetchone()
    if r is None or not access.allows(r["project"], "viewer"):
        raise ProjectError(f"no ticket {key}", 404)
    if not access.allows(r["project"], need):
        raise ProjectError("your role in this project cannot do that", 403)


def require_project(con: sqlite3.Connection, access: Access, project: str, need: str) -> None:
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone() or not access.allows(
        project, "viewer"
    ):
        raise ProjectError("no such project", 404)
    if not access.allows(project, need):
        raise ProjectError("your role in this project cannot do that", 403)


def visible_keys(con: sqlite3.Connection, access: Access) -> set[str] | None:
    """The ticket keys a person may see, or None for all of them."""
    if access.everything:
        return None
    ids = sorted(access.project_ids)
    if not ids:
        return set()
    q = ",".join("?" * len(ids))
    return {r["key"] for r in con.execute(f"SELECT key FROM tickets WHERE project IN ({q})", ids)}


def repos_for(con: sqlite3.Connection, access: Access, need: str) -> set[str] | None:
    """The repos of the projects where a person has at least `need`, or None for every repo."""
    if access.everything:
        return None
    ids = [p for p in access.project_ids if access.allows(p, need)]
    return {r for p in ids for r in project_repo_names(con, p)}


def tracker_key_for(con: sqlite3.Connection, access: Access, repo: str) -> str | None:
    """Where a person may file work on `repo`: the first tracker key of a project of theirs that has it."""
    for r in con.execute(
        "SELECT p.id, p.tracker_keys FROM projects p JOIN project_repos x ON x.project = p.id WHERE x.repo = ?"
        " ORDER BY x.position, p.id",
        (repo,),
    ):
        if access.allows(r["id"], "operator") and r["tracker_keys"]:
            return r["tracker_keys"].split(",")[0]
    return None


def in_clause(keys: set[str]) -> tuple[str, list[str]]:
    ks = sorted(keys)
    return ",".join("?" * len(ks)) or "NULL", ks


# ------------------------------------------------------------------------------------------------ projects


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s


def _clean_keys(raw: list[str] | str) -> list[str]:
    items = raw if isinstance(raw, list) else raw.split(",")
    keys = []
    for k in items:
        k = k.strip().upper()
        if not k:
            continue
        if not _KEY.match(k):
            raise ProjectError(f"'{k}' is not a tracker key: 2 to 10 capital letters or digits, starting with a letter")
        if k not in keys:
            keys.append(k)
    return keys


def _key_owner(con: sqlite3.Connection, key: str, except_project: str | None = None) -> str | None:
    for r in con.execute("SELECT id, tracker_keys FROM projects"):
        if r["id"] != except_project and key in r["tracker_keys"].split(","):
            return r["id"]
    return None


def create_project(
    con: sqlite3.Connection,
    name: str,
    tracker_keys: list[str] | str,
    description: str = "",
    repos: list[str] | None = None,
    *,
    known_repos: set[str],
) -> dict:
    name = " ".join(name.split())
    if not 1 <= len(name) <= 60:
        raise ProjectError("give the project a name of up to 60 characters")
    pid = _slug(name)
    if not _ID.match(pid):
        raise ProjectError("the name needs some letters or digits")
    if con.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone():
        raise ProjectError(f"there is already a project called '{name}'", 409)
    keys = _clean_keys(tracker_keys)
    if not keys:
        raise ProjectError("give the project a tracker key, such as PAY: it is the prefix of its tickets (PAY-12)")
    for k in keys:
        if (owner := _key_owner(con, k)) is not None:
            raise ProjectError(f"the tracker key {k} already belongs to the project '{owner}'", 409)
    repos = list(dict.fromkeys(repos or []))
    for r in repos:
        if r not in known_repos:
            raise ProjectError(f"unknown repo '{r}'")
    con.execute(
        "INSERT INTO projects (id, name, description, tracker_keys, created_at) VALUES (?, ?, ?, ?, ?)",
        (pid, name, description.strip()[:400], ",".join(keys), time.time()),
    )
    for i, r in enumerate(repos):
        con.execute("INSERT INTO project_repos (project, repo, position) VALUES (?, ?, ?)", (pid, r, i))
    return get_project(con, pid)


def update_project(
    con: sqlite3.Connection,
    pid: str,
    *,
    name: str | None = None,
    description: str | None = None,
    tracker_keys: list[str] | str | None = None,
) -> dict:
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone():
        raise ProjectError("no such project", 404)
    if name is not None:
        name = " ".join(name.split())
        if not 1 <= len(name) <= 60:
            raise ProjectError("give the project a name of up to 60 characters")
        con.execute("UPDATE projects SET name = ? WHERE id = ?", (name, pid))
    if description is not None:
        con.execute("UPDATE projects SET description = ? WHERE id = ?", (description.strip()[:400], pid))
    if tracker_keys is not None:
        keys = _clean_keys(tracker_keys)
        if not keys:
            raise ProjectError("a project needs at least one tracker key")
        for k in keys:
            if (owner := _key_owner(con, k, pid)) is not None:
                raise ProjectError(f"the tracker key {k} already belongs to the project '{owner}'", 409)
        old = (
            con.execute("SELECT tracker_keys FROM projects WHERE id = ?", (pid,)).fetchone()["tracker_keys"].split(",")
        )
        gone = [k for k in old if k and k not in keys]
        for k in gone:
            if con.execute("SELECT 1 FROM tickets WHERE project = ? AND key LIKE ?", (pid, f"{k}-%")).fetchone():
                raise ProjectError(f"the tracker key {k} still has tickets in this project", 409)
        con.execute("UPDATE projects SET tracker_keys = ? WHERE id = ?", (",".join(keys), pid))
    return get_project(con, pid)


def delete_project(con: sqlite3.Connection, pid: str) -> None:
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone():
        raise ProjectError("no such project", 404)
    n = con.execute("SELECT COUNT(*) FROM tickets WHERE project = ?", (pid,)).fetchone()[0]
    if n:
        raise ProjectError(
            f"this project still has {n} ticket{'s' if n != 1 else ''}; a project with history cannot be deleted", 409
        )
    with db.transaction(con):
        knowledge_part.forget(con, pid)
        con.execute("DELETE FROM projects WHERE id = ?", (pid,))


def get_project(con: sqlite3.Connection, pid: str, *, members: bool = False) -> dict:
    r = con.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
    if r is None:
        raise ProjectError("no such project", 404)
    out = {
        "id": r["id"],
        "name": r["name"],
        "description": r["description"],
        "tracker_keys": [k for k in r["tracker_keys"].split(",") if k],
        "repos": [
            x["repo"] for x in con.execute("SELECT repo FROM project_repos WHERE project = ? ORDER BY position", (pid,))
        ],
        "tickets": con.execute("SELECT COUNT(*) FROM tickets WHERE project = ?", (pid,)).fetchone()[0],
        "member_count": con.execute("SELECT COUNT(*) FROM project_members WHERE project = ?", (pid,)).fetchone()[0],
        "created_at": r["created_at"],
    }
    if members:
        out["members"] = [
            dict(x)
            for x in con.execute(
                "SELECT u.id AS user_id, u.name, u.email, m.role, m.added_at, u.disabled_at IS NOT NULL AS disabled"
                " FROM project_members m JOIN users u ON u.id = m.user_id WHERE m.project = ?"
                " ORDER BY CASE m.role WHEN 'manager' THEN 0 WHEN 'operator' THEN 1 ELSE 2 END, u.name",
                (pid,),
            )
        ]
    return out


def list_projects(con: sqlite3.Connection, access: Access) -> list[dict]:
    out = []
    for r in con.execute("SELECT id FROM projects ORDER BY name COLLATE NOCASE"):
        if access.allows(r["id"], "viewer"):
            p = get_project(con, r["id"])
            p["role"] = access.role(r["id"])
            out.append(p)
    return out


def set_repos(
    con: sqlite3.Connection, pid: str, repos: list[str], *, known_repos: set[str], open_repos_of: set[str]
) -> dict:
    """Replace the project's repos. `open_repos_of`: repos that an unfinished ticket of this project is working on:
    they cannot be taken away until it is done."""
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (pid,)).fetchone():
        raise ProjectError("no such project", 404)
    repos = list(dict.fromkeys(repos))
    for r in repos:
        if r not in known_repos:
            raise ProjectError(f"unknown repo '{r}'")
    held = sorted(open_repos_of - set(repos))
    if held:
        raise ProjectError(
            f"{', '.join(held)} is in use by an unfinished ticket in this project; finish or stop it first", 409
        )
    con.execute("DELETE FROM project_repos WHERE project = ?", (pid,))
    for i, r in enumerate(repos):
        con.execute("INSERT INTO project_repos (project, repo, position) VALUES (?, ?, ?)", (pid, r, i))
    return get_project(con, pid)


def unfinished_repos(con: sqlite3.Connection, pid: str, terminal_states: set[str]) -> set[str]:
    out = set()
    for r in con.execute("SELECT key, repo, state FROM tickets WHERE project = ?", (pid,)):
        if r["state"] in terminal_states:
            continue
        out.add(r["repo"])
        out.update(x["repo"] for x in con.execute("SELECT repo FROM ticket_repos WHERE ticket = ?", (r["key"],)))
    return out


# ------------------------------------------------------------------------------------------------ members


def add_member(con: sqlite3.Connection, pid: str, email: str, role: str) -> dict:
    if role not in PROJECT_ROLES:
        raise ProjectError(f"the role must be one of: {', '.join(PROJECT_ROLES)}")
    u = con.execute("SELECT id, role, disabled_at FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
    if u is None:
        raise ProjectError("no account has that email: ask an admin to create it first", 404)
    if u["role"] == "admin":
        raise ProjectError("admins already see every project")
    if con.execute("SELECT 1 FROM project_members WHERE project = ? AND user_id = ?", (pid, u["id"])).fetchone():
        raise ProjectError("they are already in this project", 409)
    con.execute(
        "INSERT INTO project_members (project, user_id, role, added_at) VALUES (?, ?, ?, ?)",
        (pid, u["id"], role, time.time()),
    )
    return get_project(con, pid, members=True)


def set_member_role(con: sqlite3.Connection, pid: str, user_id: str, role: str) -> dict:
    if role not in PROJECT_ROLES:
        raise ProjectError(f"the role must be one of: {', '.join(PROJECT_ROLES)}")
    cur = con.execute("UPDATE project_members SET role = ? WHERE project = ? AND user_id = ?", (role, pid, user_id))
    if cur.rowcount == 0:
        raise ProjectError("they are not in this project", 404)
    return get_project(con, pid, members=True)


def remove_member(con: sqlite3.Connection, pid: str, user_id: str) -> dict:
    cur = con.execute("DELETE FROM project_members WHERE project = ? AND user_id = ?", (pid, user_id))
    if cur.rowcount == 0:
        raise ProjectError("they are not in this project", 404)
    return get_project(con, pid, members=True)


def memberships_of(con: sqlite3.Connection, user_id: str) -> list[dict]:
    return [
        dict(r)
        for r in con.execute(
            "SELECT p.id, p.name, m.role FROM project_members m JOIN projects p ON p.id = m.project"
            " WHERE m.user_id = ? ORDER BY p.name COLLATE NOCASE",
            (user_id,),
        )
    ]


# ---------------------------------------------------------------------------------- which project a ticket is in


def project_for_key(con: sqlite3.Connection, ticket_key: str) -> str | None:
    """'PAY-12' is in the project that owns the tracker key PAY."""
    prefix = ticket_key.rsplit("-", 1)[0]
    for r in con.execute("SELECT id, tracker_keys FROM projects"):
        if prefix in r["tracker_keys"].split(","):
            return r["id"]
    return None


def all_tracker_keys(con: sqlite3.Connection) -> list[str]:
    keys: list[str] = []
    for r in con.execute("SELECT tracker_keys FROM projects"):
        keys += [k for k in r["tracker_keys"].split(",") if k]
    return keys


def primary_repo(con: sqlite3.Connection, project: str | None, spec_repos: dict) -> str:
    """The repo a new ticket starts on: the project's first repo that exists, else the first repo there is."""
    if project:
        for r in con.execute("SELECT repo FROM project_repos WHERE project = ? ORDER BY position", (project,)):
            if r["repo"] in spec_repos:
                return r["repo"]
    return next(iter(spec_repos))


def assign_ticket(con: sqlite3.Connection, key: str, project: str | None, repo: str) -> None:
    con.execute("UPDATE tickets SET project = ? WHERE key = ?", (project, key))
    con.execute("INSERT OR IGNORE INTO ticket_repos (ticket, repo) VALUES (?, ?)", (key, repo))


def project_repo_names(con: sqlite3.Connection, pid: str | None) -> list[str]:
    if not pid:
        return []
    rows = con.execute("SELECT repo FROM project_repos WHERE project = ? ORDER BY position", (pid,))
    return [r["repo"] for r in rows]


def child_repo(con: sqlite3.Connection, project: str | None, wanted: str, spec_repos: dict) -> str:
    """The repo a mission child runs on: the one the Lead named if the project uses it, else the project's first.
    A name outside the project is ignored, never obeyed: that is the boundary between projects."""
    if wanted and wanted in project_repo_names(con, project) and wanted in spec_repos:
        return wanted
    return primary_repo(con, project, spec_repos)


def add_ticket_repos(con: sqlite3.Connection, key: str, repos: list[str]) -> None:
    for r in repos:
        con.execute("INSERT OR IGNORE INTO ticket_repos (ticket, repo) VALUES (?, ?)", (key, r))


def ticket_repo_names(con: sqlite3.Connection, key: str) -> list[str]:
    return [r["repo"] for r in con.execute("SELECT repo FROM ticket_repos WHERE ticket = ? ORDER BY rowid", (key,))]


# ------------------------------------------------------------------------------------------------ repos


def _check_repo_url(raw: str) -> str:
    raw = raw.strip()
    if not raw or any(c.isspace() or ord(c) < 32 for c in raw):
        raise ProjectError("enter the repo's web address, such as https://github.com/acme/api")
    try:
        u = urlsplit(raw)
        u.port  # noqa: B018 - validates the port
    except ValueError:
        raise ProjectError("that is not a valid address") from None
    if u.scheme != "https":
        raise ProjectError("only https addresses are allowed")
    if u.username is not None or u.password is not None or "@" in u.netloc:
        raise ProjectError(
            "the address must not contain a username or password: access comes from the git host settings"
        )
    host = (u.hostname or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass  # a name, as it should be
    else:
        raise ProjectError("use the git host's name, not an IP address")
    if not _HOST.match(host) or host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        raise ProjectError("that host is not allowed")
    path = u.path.rstrip("/")
    if len([p for p in path.split("/") if p]) < 2 or u.query or u.fragment:
        raise ProjectError("use the repo's own address: https://host/owner/name")
    return f"https://{host}" + (f":{u.port}" if u.port else "") + path


def _clone_name(url: str) -> str:
    return url.rstrip("/").split("/")[-1].removesuffix(".git").lower()


def add_repo(con: sqlite3.Connection, spec_repos: dict, name: str, url: str, default_branch: str = "main") -> dict:
    name = name.strip()
    if not _REPO.match(name):
        raise ProjectError("a repo name is letters, digits, dots, dashes or underscores")
    if name in spec_repos:
        raise ProjectError(f"there is already a repo called '{name}'", 409)
    url = _check_repo_url(url)
    branch = default_branch.strip() or "main"
    if not _BRANCH.match(branch) or ".." in branch:
        raise ProjectError("that is not a valid branch name")
    for other, spec in spec_repos.items():
        # the workspace keeps one clone per repo, named after the last part of the address
        if _clone_name(spec.url) == _clone_name(url):
            raise ProjectError(f"'{other}' already uses a repo called {_clone_name(url)}: clones would collide", 409)
    con.execute(
        "INSERT INTO extra_repos (name, url, default_branch, added_at) VALUES (?, ?, ?, ?)",
        (name, url, branch, time.time()),
    )
    return {"name": name, "url": url, "default_branch": branch}


def delete_repo(con: sqlite3.Connection, name: str) -> None:
    if not con.execute("SELECT 1 FROM extra_repos WHERE name = ?", (name,)).fetchone():
        raise ProjectError(
            "only a repo added from the console can be removed here; the others are in factory.yaml", 409
        )
    for table, col, what in (
        ("project_repos", "repo", "a project"),
        ("tickets", "repo", "a ticket"),
        ("ticket_repos", "repo", "a ticket"),
    ):
        if con.execute(f"SELECT 1 FROM {table} WHERE {col} = ?", (name,)).fetchone():
            raise ProjectError(f"'{name}' is still used by {what}: disconnect it first", 409)
    con.execute("DELETE FROM extra_repos WHERE name = ?", (name,))
    con.execute("DELETE FROM control WHERE key = ?", (f"readiness:{name}",))


def apply_repos(f: Factory, con: sqlite3.Connection) -> None:
    """Merge the console-added repos into the loaded config (YAML wins on a name clash). Cheap: call it where the
    config is read, as integrations do."""
    from .config import RepoSpec

    for r in con.execute("SELECT name, url, default_branch, profile FROM extra_repos"):
        if r["name"] not in f.spec.repos:
            f.added_repos.add(r["name"])
            f.spec.repos[r["name"]] = RepoSpec(url=r["url"], default_branch=r["default_branch"], profile=r["profile"])


def describe_repos(con: sqlite3.Connection, spec_repos: dict) -> list[dict]:
    extra = {r["name"] for r in con.execute("SELECT name FROM extra_repos")}
    links: dict[str, list[dict]] = {}
    for r in con.execute(
        "SELECT pr.repo, p.id, p.name FROM project_repos pr JOIN projects p ON p.id = pr.project"
        " ORDER BY p.name COLLATE NOCASE"
    ):
        links.setdefault(r["repo"], []).append({"id": r["id"], "name": r["name"]})
    used = {r["repo"]: r["n"] for r in con.execute("SELECT repo, COUNT(*) AS n FROM tickets GROUP BY repo")}
    return [
        {
            "name": name,
            "url": spec.url,
            "default_branch": spec.default_branch,
            "source": "console" if name in extra else "factory.yaml",
            "projects": links.get(name, []),
            "tickets": used.get(name, 0),
        }
        for name, spec in spec_repos.items()
    ]
