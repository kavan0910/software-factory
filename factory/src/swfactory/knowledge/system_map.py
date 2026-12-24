"""The system map: what every repo is for, which routes it serves, which it calls, and so who uses whom.

Each fact says whether it was detected in the code or declared in the repo's `.factory/system.yaml`, and at which
commit. The map is read again when a default branch moves, from the runner's tick.

Who may see what: everything that leaves here is for one project (`Scope`). A repo can be in several projects, so a
caller, a dependency or a route that belongs to a repo outside this one is only ever "outside this project".

Which repo a call reaches is not written anywhere, so it is worked out in this order: the caller's own routes, then
those of repos it shares a project with or says it depends on, then any other repo's. The first that has the route wins;
two projects that both have a GET /api/users are not taken for each other's callers.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from swf_base.git import WorkspaceError
from swf_base.redaction import redact

from .. import db, projects
from . import detect, source
from .paths import ANY, Call, Route, best, shape

OUTSIDE = "outside this project"
WANTED = "system_map_wanted"
TICK_S = 20.0  # after this long the rest of the repos wait for the next tick
Key = tuple[str, str]


# ------------------------------------------------------------------------------------------------ keeping it up to date


def refresh(con: sqlite3.Connection, repo: str, url: str, branch: str, stores: Path, now: float) -> bool:
    """Fetch one repo's default branch and read it again if it moved. True when the map changed. Never raises for a
    repo that cannot be read: what was known stays, with the reason and its commit beside it."""
    old = con.execute("SELECT sha, version, error FROM map_repos WHERE repo = ?", (repo,)).fetchone()
    try:
        store = stores / repo
        sha = source.fetch(store, url, branch)
        if old and old["sha"] == sha and old["version"] == detect.VERSION:
            con.execute("UPDATE map_repos SET checked_at = ?, error = '' WHERE repo = ?", (now, repo))
            return False
        src = source.Source(store, sha)
        facts = detect.scan(src)
    except Exception as e:  # noqa: BLE001 - any repo can be broken in any way; the line must go on
        slow = isinstance(e, subprocess.TimeoutExpired)
        known = isinstance(e, WorkspaceError | OSError)
        why = "it took too long to answer" if slow else redact(str(e)).strip() if known else type(e).__name__
        why = detect.line_of_text((why.splitlines() or ["unknown"])[-1], 300)
        con.execute(
            "INSERT INTO map_repos (repo, checked_at, error) VALUES (?, ?, ?)"
            " ON CONFLICT (repo) DO UPDATE SET checked_at = excluded.checked_at, error = excluded.error",
            (repo, now, why),
        )
        if not old or old["error"] != why:  # said once, not on every try
            db.event(con, None, "system_map_error", now, repo=repo, error=why)
        return False
    save(con, repo, sha, facts, src.files, now)
    db.event(con, None, "system_map", now, repo=repo, sha=sha[:12], routes=len(facts.routes), calls=len(facts.calls))
    return True


def about(facts: detect.Facts) -> dict:
    say = facts.declared
    told = {k: "declared" if say.get(k) else "detected" for k in ("purpose", "owner", "kind")}
    return {
        **{k: getattr(facts, k) for k in ("purpose", "owner", "kind", "provides", "needs", "notes")},
        "sources": told,
        "depends_on": say.get("depends_on", []),
        "hosts": say.get("hosts", []),
        "unknown_servers": facts.unknown_servers,
        "unknown_languages": facts.unknown_languages,
        "unread_calls": [{"file": f, "line": n} for f, n in facts.unread_calls[:100]],
        "unread_calls_total": len(facts.unread_calls),
    }


def save(con: sqlite3.Connection, repo: str, sha: str, facts: detect.Facts, files: list[str], now: float) -> None:
    with db.transaction(con):
        con.execute(
            "INSERT INTO map_repos (repo, sha, version, checked_at, scanned_at, about_json, files_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (repo) DO UPDATE SET sha = excluded.sha, error = '',"
            " version = excluded.version, checked_at = excluded.checked_at, scanned_at = excluded.scanned_at,"
            " about_json = excluded.about_json, files_json = excluded.files_json",
            (repo, sha, detect.VERSION, now, now, json.dumps(about(facts)), json.dumps(files)),
        )
        con.execute("DELETE FROM map_facts WHERE repo = ?", (repo,))
        con.executemany(
            "INSERT INTO map_facts (repo, kind, source, sha, method, path, file, line, data_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (repo, kind, how, sha, x.method, x.path, x.file, x.line, json.dumps(data))
                for kind, how, x, data in _facts(facts)
            ],
        )


def _facts(facts: detect.Facts):
    """(kind, detected|declared, the route or call, more about it), with what the repo declares applied on top."""
    lists = ("serves", "calls", "not_serves", "not_calls")
    say = {k: [detect.parse_op(x) for x in facts.declared.get(k, [])] for k in lists}

    def dropped(x: Route | Call, ops: list[tuple[str, str]]) -> bool:
        return any(m in (ANY, x.method) and shape(p) == shape(x.path) for m, p in ops)

    served = {r.key: r for r in [*facts.documented, *facts.routes]}  # the code's own word wins over a document's
    declared = {(m, shape(p)): Route(m, p, detect.SYSTEM_FILE) for m, p in say["serves"]}
    for r in {**served, **{k: r for k, r in declared.items() if k not in served}}.values():
        if r.key not in declared and dropped(r, say["not_serves"]):
            continue
        more = {k: v for k, v in asdict(r).items() if k in ("framework", "exact", "needs", "gives")}
        yield "route", "declared" if r.key in declared else "detected", r, more
    for c in facts.calls:
        if not dropped(c, say["not_calls"]):
            yield "call", "detected", c, {"host": c.host, "loose": c.loose}
    for m, p in say["calls"]:
        yield "call", "declared", Call(m, p, detect.SYSTEM_FILE), {"host": "", "loose": False}


def stores_of(f) -> Path:
    return f.path(f.spec.paths.work) / "maps"


def due(con: sqlite3.Connection, f, now: float) -> list[str]:
    seen = {r["repo"]: r["checked_at"] for r in con.execute("SELECT repo, checked_at FROM map_repos")}
    wanted, every_s = {r for r in db.get_control(con, WANTED).split(",") if r}, f.spec.system_map.every_min * 60
    late = [r for r in f.spec.repos if r in wanted or r not in seen or now - seen[r] >= every_s]
    return sorted(late, key=lambda r: (r not in wanted, seen.get(r, 0)))  # asked for first, then the longest ago


def tick(line) -> None:
    """Look at the repos that were not looked at for a while. An extra: whatever goes wrong, the line goes on."""
    con, f = line.con, line.f
    if not f.spec.system_map.enabled:
        return
    try:
        began = time.monotonic()
        for repo in due(con, f, line.clock()):
            spec = f.spec.repos[repo]
            wanted = [r for r in db.get_control(con, WANTED).split(",") if r and r != repo]
            db.set_control(con, WANTED, ",".join(wanted))
            refresh(con, repo, spec.url, spec.default_branch, stores_of(f), line.clock())
            if time.monotonic() - began > TICK_S:
                break
        for r in con.execute("SELECT repo FROM map_repos").fetchall():
            if r["repo"] not in f.spec.repos:  # the factory no longer works on it
                con.execute("DELETE FROM map_repos WHERE repo = ?", (r["repo"],))
    except Exception as e:  # noqa: BLE001
        db.event(con, None, "system_map_error", line.clock(), error=type(e).__name__)


def ask(con: sqlite3.Connection, repos: list[str]) -> None:
    """Have the runner look at these repos on its next tick."""
    have = [r for r in db.get_control(con, WANTED).split(",") if r]
    db.set_control(con, WANTED, ",".join(dict.fromkeys([*have, *repos])))


# ------------------------------------------------------------------------------------------------ reading it


@dataclass
class Repo:
    name: str
    sha: str | None
    error: str
    scanned_at: float | None
    about: dict
    routes: dict[Key, Route]
    calls: list[Call]
    declared: set  # keys of the declared routes, and ("call", method, path) of the declared calls

    @property
    def cannot_call(self) -> list[str]:
        """Languages in it whose calls the factory cannot see."""
        return self.about.get("unknown_languages", [])


@dataclass
class Use:
    """One call, and the route it reaches."""

    caller: str
    call: Call
    provider: str
    route: Key


class Map:
    """Every repo's facts, read once. Not for showing: `Scope` is what a project may see of it."""

    def __init__(self, con: sqlite3.Connection):
        self.repos: dict[str, Repo] = {}
        for r in con.execute("SELECT * FROM map_repos ORDER BY repo"):
            about = json.loads(r["about_json"])
            self.repos[r["repo"]] = Repo(r["repo"], r["sha"], r["error"], r["scanned_at"], about, {}, [], set())
        for x in con.execute("SELECT * FROM map_facts ORDER BY id"):
            data, home = json.loads(x["data_json"]), self.repos[x["repo"]]
            base = (x["method"], x["path"], x["file"], x["line"])
            if x["kind"] == "route":
                route = Route(*base, data["framework"], data["exact"], data["needs"], data["gives"])
                home.routes[route.key] = route
            else:
                home.calls.append(Call(*base, data["host"], data["loose"]))
            if x["source"] == "declared":
                home.declared.add(route.key if x["kind"] == "route" else ("call", x["method"], x["path"]))
        self.projects: dict[str, set[str]] = {}
        for r in con.execute("SELECT project, repo FROM project_repos"):
            self.projects.setdefault(r["repo"], set()).add(r["project"])
        self.known = set(self.repos) | set(self.projects) | {r[0] for r in con.execute("SELECT name FROM extra_repos")}

    def depends(self, a: str, b: str) -> bool:
        """a says it needs b, by its name or by a package b provides."""
        about = self.repos[a].about
        named = {b, *(self.repos[b].about.get("provides", []) if b in self.repos else [])}
        return bool(named & {*about.get("depends_on", []), *about.get("needs", [])})

    def reaches(self, caller: str, call: Call, routes: dict[str, dict] | None = None) -> list[tuple[str, Key]]:
        """[(repo, route)] a call may reach. `routes` replaces what some repos serve (a commit being checked)."""
        serves = lambda r: (routes or {}).get(r, self.repos[r].routes)  # noqa: E731
        if call.host:  # a real host name: only a repo that says it answers to it
            others = [r for r, x in self.repos.items() if call.host in x.about.get("hosts", [])]
            return [(r, k) for r in others if (k := best(call, serves(r)))]
        if caller in self.repos and (own := best(call, serves(caller))):
            return [(caller, own)]
        mine, others = self.projects.get(caller, set()), [r for r in self.repos if r != caller]
        near = [r for r in others if mine & self.projects.get(r, set()) or self.depends(caller, r)]
        for group in (near, [r for r in others if r not in near]):
            hits = [(r, k) for r in group if (k := best(call, serves(r)))]
            if hits:
                return hits
        return []

    def uses_of(self, provider: str, routes: dict[Key, Route] | None = None) -> list[Use]:
        """Every known call that reaches this repo."""
        instead = {provider: routes} if routes is not None else None
        return [
            Use(r.name, c, provider, k)
            for r in self.repos.values()
            for c in r.calls
            for p, k in self.reaches(r.name, c, instead)
            if p == provider
        ]


class Scope:
    """What one project may see. `own`: the ticket's repo, which its people always see."""

    def __init__(self, con: sqlite3.Connection, project: str | None, own: str | None = None):
        self.map = Map(con)
        self.names = list(dict.fromkeys([*([own] if own else []), *projects.project_repo_names(con, project)]))
        self.repos = [self.map.repos[n] for n in self.names if n in self.map.repos]

    def name(self, repo: str) -> str:
        return repo if repo in self.names else OUTSIDE

    def depends_on(self, repo: Repo) -> list[dict]:
        out = {}
        for x in repo.about.get("depends_on", []):
            shown = OUTSIDE if x in self.map.known and x not in self.names else x
            out[shown] = "declared"
        for other in self.repos:
            if other is not repo and other.name not in out and self.map.depends(repo.name, other.name):
                out[other.name] = "detected"
        return [{"name": k, "source": v} for k, v in out.items()]

    def uses(self) -> list[dict]:
        """Every call between repos, and inside one, that this project may see; one with an end outside it does not say
        which repo that is, nor where in it."""
        out = []
        for r in self.map.repos.values():
            mine = r.name in self.names
            for c in r.calls:
                for p, k in self.map.reaches(r.name, c):
                    if not mine and p not in self.names:
                        continue
                    route = self.map.repos[p].routes[k]
                    out.append(
                        {
                            "caller": self.name(r.name),
                            "file": c.file if mine else "",
                            "line": c.line if mine else 0,
                            "provider": self.name(p),
                            "op": route.op if p in self.names else c.op,
                            "source": "declared" if ("call", c.method, c.path) in r.declared else "detected",
                            "sha": r.sha if mine else None,
                        }
                    )
        kept, seen = [], set()
        for u in out:
            key = (u["caller"], u["file"], u["line"], u["provider"], u["op"])
            if key not in seen:
                seen.add(key)
                kept.append(u)
        return kept

    def who_uses(self, op: str) -> dict:
        """The callers of a route ("GET /api/tasks/{id}", or a path for every method)."""
        method, path = detect.parse_op(op)
        served = [
            {"repo": r.name, "op": x.op, "file": x.file, "line": x.line, "sha": r.sha}
            for r in self.repos
            for x in r.routes.values()
            if shape(x.path) == shape(path) and (method == x.method or ANY in (method, x.method))
        ]
        ops = {(s["repo"], s["op"]) for s in served}
        return {
            "route": f"{method} {path}" if method != ANY else path,
            "served_by": served,
            "callers": [u for u in self.uses() if (u["provider"], u["op"]) in ops],
            "not_known": self.not_known(),
        }

    def not_known(self) -> list[str]:
        """What the answers above leave out, so that "no callers" is never read as "nobody calls it"."""
        out = []
        for n in self.names:
            r = self.map.repos.get(n)
            if r is None or not r.sha:
                out.append(f"{n} has not been read" + (f": {r.error}" if r and r.error else " yet"))
                continue
            if r.error:
                out.append(f"{n} was last read at {r.sha[:12]}: {r.error}")
            if r.about.get("unknown_servers"):
                out.append(f"the routes {n} serves with {', '.join(r.about['unknown_servers'])} are not read")
            if r.cannot_call:
                out.append(f"code in {n} written in {', '.join(r.cannot_call)} is not read")
            if r.about.get("unread_calls_total"):
                out.append(f"{n} makes {r.about['unread_calls_total']} calls to an address only known when it runs")
            out += [f"{n}: {x}" for x in r.about.get("notes", [])]
        return out

    def view(self) -> dict:
        """The whole map of a project, for the console and the MCP server."""
        return {
            "components": [
                {
                    "repo": r.name,
                    "sha": r.sha,
                    "scanned_at": r.scanned_at,
                    "error": r.error,
                    **{k: r.about.get(k, "") for k in ("purpose", "owner", "kind")},
                    "sources": r.about.get("sources", {}),
                    "depends_on": self.depends_on(r),
                    "routes": [
                        {
                            "op": x.op,
                            "file": x.file,
                            "line": x.line,
                            "exact": x.exact,
                            "source": "declared" if k in r.declared else "detected",
                        }
                        for k, x in r.routes.items()
                    ],
                }
                for r in self.repos
            ],
            "uses": self.uses(),
            "unmatched": [
                {"caller": r.name, "op": c.op, "host": c.host, "file": c.file, "line": c.line}
                for r in self.repos
                for c in r.calls
                if not self.map.reaches(r.name, c)
            ],
            "not_known": self.not_known(),
        }
