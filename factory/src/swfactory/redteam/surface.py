"""What there is to attack, and what became of each operation (Security Lab).

The API description says what the target admits to. The source says what it really serves, and the source findings say
where a flaw is likely. This joins the three, and keeps one row per operation and campaign, so "nothing found" can
always be told from "never tried".
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..source_review import imports

METHODS = "get|post|put|patch|delete"
PY_ROUTE = re.compile(rf"^[ \t]*@\w+\.({METHODS})\(\s*(?:path\s*=\s*)?[\"']([^\"']*)[\"']", re.M)
JS_ROUTE = re.compile(rf"\b(?:app|router|server|fastify)\.({METHODS})\(\s*[\"'`]([^\"'`]*)[\"'`]")
JS_SERVER = re.compile(r"""(?:from|require\()\s*['"](?:express|fastify|hono|koa-router|@koa/router)['"]""")
OWN_PREFIX = re.compile(r"\b(?:APIRouter|Blueprint)\([^)]*?\b(?:url_)?prefix\s*=\s*[\"']([^\"']*)[\"']", re.S)
MOUNT = re.compile(
    r"\binclude_router\([^)]*?\bprefix\s*=\s*[\"']([^\"']*)[\"']|\b(?:app|router)\.use\(\s*[\"'`](/[^\"'`]*)[\"'`]",
    re.S,
)
SKIP = re.compile(r"(^|/)(tests?|node_modules|dist|build|vendor|__tests__|\.venv)(/|$)|(^|/)test_|\.(test|spec)\.")

# What can become of an operation. Only `reproduced` and `blocked` are answers.
QUEUED, TESTING, SKIPPED = "queued", "testing", "skipped"
NOT_CHOSEN, OUT_OF_SCOPE, UNDOCUMENTED = "not-chosen", "out-of-scope", "undocumented"
ANSWERED = ("reproduced", "blocked")


def _shape(path: str) -> str:
    """The path without its parameters' names: {task_id}, :id and <int:id> are the same hole."""
    return re.sub(r"\{[^}]*\}|:\w+|<[^>]*>", "{}", path).rstrip("/") or "/"


def routes(tree: Path, files: list[str]) -> list[dict]:
    """The operations the source declares: {method, paths, file}. `paths` holds the path under every place its router
    could be mounted, because which router is mounted where is only known when the app runs."""
    found, mounts = [], {""}
    for name in files:
        if SKIP.search(name) or not name.endswith((".py", ".js", ".ts", ".mjs", ".cjs")):
            continue
        text = (tree / name).read_text(errors="replace")
        python = name.endswith(".py")
        if not python and not JS_SERVER.search(text):  # a browser's api.get("/x") is a call, not a route
            continue
        mounts |= {a or b for a, b in MOUNT.findall(text)}
        own = OWN_PREFIX.search(text)
        for method, path in (PY_ROUTE if python else JS_ROUTE).findall(text):
            found.append({"method": method.upper(), "path": (own[1] if own else "") + path, "file": name})
    return [
        {**r, "paths": sorted(_shape(m.rstrip("/") + r["path"]) for m in mounts)} for r in found if r["path"] or mounts
    ]


def join(ops: list[dict], declared: list[dict]) -> tuple[dict[str, str], list[dict]]:
    """({operation: the file that serves it}, the routes no documented operation accounts for)."""
    known = {(o["method"], _shape(o["path"])): f"{o['method']} {o['path']}" for o in ops}
    where, missing = {}, []
    for r in declared:
        hits = [known[k] for p in r["paths"] if (k := (r["method"], p)) in known]
        for op in hits:
            where[op] = r["file"]
        if not hits:
            missing.append(r)
    return where, missing


def affected(tree: Path, files: list[str], changed: list[str]) -> list[dict]:
    """The declared routes a change can reach, nearest first: routes in a changed file, then routes whose file imports
    a changed one (directly or through others), then the routes that a changed file (an app's main) brings in."""
    declared = routes(tree, files)
    code = {f for f in files if f.endswith((".py", ".js", ".ts", ".mjs", ".cjs")) and not SKIP.search(f)}
    hit = code & set(changed)
    if not declared or not hit:
        return []
    uses = {f: imports(tree, f, code) for f in code}

    def distance(start: str, goals: set[str]) -> int | None:
        seen, edge, steps_ = {start}, [start], 0
        while edge:
            if goals & set(edge):
                return steps_
            edge = [n for f in edge for n in uses[f] if n not in seen and not seen.add(n)]
            steps_ += 1
        return None

    near = {}
    for file in {r["file"] for r in declared}:
        d = distance(file, hit)
        if d is None and any(distance(f, {file}) is not None for f in hit):
            d = len(code)  # after everything that uses the change
        if d is not None:
            near[file] = d
    return sorted((r for r in declared if r["file"] in near), key=lambda r: near[r["file"]])


def suspects(con, repo: str, where: dict[str, str]) -> dict[str, list[str]]:
    """{operation: titles of the open source findings in the file that serves it}: attack these first."""
    out: dict[str, list[str]] = {}
    for f in con.execute(
        "SELECT file, title FROM source_findings WHERE repo = ? AND status IN ('open', 'filed', 'unsure')"
        " AND source IN ('review', 'semgrep') ORDER BY id",
        (repo,),
    ):
        for op, file in where.items():
            if file == f["file"]:
                out.setdefault(op, []).append(f["title"])
    return out


def note(con, campaign: str, op: str, status: str, at: float, why: str = "", because: str | None = None) -> None:
    con.execute(
        "INSERT INTO redteam_ops (campaign, op, status, why, because, at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (campaign, op) DO UPDATE SET status = excluded.status, why = excluded.why, at = excluded.at,"
        " because = CASE WHEN excluded.because = '' THEN because ELSE excluded.because END",
        (campaign, op, status, why[:300], because or "", at),
    )


def start(con, campaign: str, ops: list[dict], missing: list[dict], scope: dict, at: float) -> None:
    for o in ops:
        allowed = o["method"] in scope["allowed_methods"] and not any(
            re.fullmatch(p, o["path"]) for p in scope.get("forbidden_paths", [])
        )
        why = "no agent chose it" if allowed else "the rules of engagement do not allow it"
        note(con, campaign, f"{o['method']} {o['path']}", NOT_CHOSEN if allowed else OUT_OF_SCOPE, at, why)
    for r in missing:
        note(
            con, campaign, f"{r['method']} {r['path'] or '/'}", UNDOCUMENTED, at,
            f"in {r['file']}, but not in the API description",
        )  # fmt: skip


def coverage(con, repos: list[str] | None = None) -> dict | None:
    """The last finished or running campaign that was not a drill, operation by operation."""
    where = "1" if repos is None else f"target IN ({','.join('?' * len(repos)) or 'NULL'})"
    c = con.execute(
        f"SELECT * FROM redteam_campaigns WHERE plants = '' AND {where}"
        " AND id IN (SELECT campaign FROM redteam_ops) ORDER BY started_at DESC LIMIT 1",
        repos or [],
    ).fetchone()
    if c is None:
        return None
    rows = [
        dict(r)
        for r in con.execute(
            "SELECT op, status, why, because, at FROM redteam_ops WHERE campaign = ? ORDER BY id", (c["id"],)
        )
    ]
    return {
        "campaign": c["id"],
        "repo": c["target"],
        "status": c["status"],
        "started_at": c["started_at"],
        "ended_at": c["ended_at"],
        "gaps": json.loads(c["gaps_json"]),
        "answered": sum(r["status"] in ANSWERED for r in rows),
        "ops": rows,
    }
