"""The console API (layer 06): read-only views over the state DB, run records and the definition, plus the operator
actions from `service.Operator`. Bound to 127.0.0.1 only: run records hold prompts and diffs, and this Mac also runs
Tailscale and ngrok. Writes need the `X-Factory: 1` header and a same-origin (or absent) Origin, so another site in
the browser can't POST to it. Files are served only from inside runs/ and the definition folders.

    factory console [--port 8787] [--run]      # --run: this process is also the one runner
    factory console --public-url https://machine.tailnet.ts.net    # also answer behind `tailscale serve`

The console has no login. `--public-url` lets everyone who can reach that address operate the factory, so use it only
for an address private to you (a tailnet, never a public tunnel).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import alerts, bench, benchviz, changes, credentials, db, projects, rag, retry, security_view, source_review
from .. import metrics as M
from ..config import Factory, load_factory
from ..harness import AgentOutputInvalid, DailyBudgetExceeded, HarnessContext, RealCallsDisabled, make_harness
from ..hooks import runs as hook_runs
from ..missions import view as mission_view
from ..service import Operator

STATIC = Path(__file__).parent / "static"  # the app (console-web build): overview at /, console at /console/
DEFINITION_DIRS = ("agents", "skills", "stages", "tools", "scorers", "benchmarks/suites", "benchmarks/variants")
HIDDEN_FLAGS = {"answers", "unanswered", "unanswered_assumed"}  # shown elsewhere, or large
MAX_TEXT = 400_000


def layout(f: Factory) -> dict:
    """Rank every state by its longest forward path from the start (back edges found by DFS are ignored), so the
    line reads left to right; global states sit on their own row. Generic: it follows stages/blueprint.yaml."""
    bp = f.blueprint
    out: dict[str, list[str]] = {}
    for t in bp.transitions:
        out.setdefault(t.from_, [])
        if t.to not in out[t.from_]:
            out[t.from_].append(t.to)
    back: set[tuple[str, str]] = set()
    seen, stack = set(), set()

    def dfs(n):
        seen.add(n)
        stack.add(n)
        for m in out.get(n, []):
            if m in stack:
                back.add((n, m))
            elif m not in seen:
                dfs(m)
        stack.discard(n)

    dfs(bp.start)
    rank = {bp.start: 0}
    changed = True
    while changed:
        changed = False
        for n, ms in out.items():
            if n not in rank:
                continue
            for m in ms:
                if (n, m) in back or bp.states[m].global_:
                    continue
                if rank.get(m, -1) < rank[n] + 1:
                    rank[m] = rank[n] + 1
                    changed = True
    lanes: dict[int, int] = {}
    nodes = []
    for name, s in bp.states.items():
        if s.global_:
            continue
        r = rank.get(name, 0)
        lane = lanes.get(r, 0)
        lanes[r] = lane + 1
        nodes.append({"id": name, "rank": r, "lane": lane})
    globals_ = [n for n, s in bp.states.items() if s.global_]
    return {"nodes": nodes, "globals": globals_, "back_edges": sorted(back), "ranks": max(rank.values()) + 1}


def _guard(base: Path, rel: str) -> Path:
    p = (base / rel).resolve()
    if base.resolve() not in p.parents and p != base.resolve():
        raise HTTPException(404, "not found")
    if not p.is_file():
        raise HTTPException(404, "not found")
    return p


def _text(p: Path) -> str:
    data = p.read_bytes()[:MAX_TEXT]
    return data.decode("utf-8", errors="replace")


class HashedFiles(StaticFiles):
    """The build's assets. Their names carry a hash of their content, so a browser never needs to ask again."""

    def file_response(self, *a, **kw):
        response = super().file_response(*a, **kw)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


class StartBody(BaseModel):
    project: str = ""
    key: str = ""
    title: str = ""
    description: str = ""
    reporter: str = "creator"


class NoteBody(BaseModel):
    note: str


class CommentBody(BaseModel):
    # Module level, like the other bodies: with postponed annotations FastAPI cannot resolve a model defined inside
    # create_app, and silently reads `body` as a query parameter instead (every console comment was a 422).
    line: int | None = None
    type: str = "change"
    body: str


class UploadBody(BaseModel):
    name: str
    content_b64: str  # the file's bytes, base64: JSON keeps the write path the same as every other console action


class QueryBody(BaseModel):
    query: str = ""
    text: str = ""


class ByoBody(BaseModel):
    enabled: bool
    provider: str | None = None
    key: str | None = None  # only ever received: no endpoint returns it, and nothing logs a request body


class ReasonBody(BaseModel):
    reason: str


class ChatTurn(BaseModel):
    who: Literal["you", "assistant"]
    text: str = Field(max_length=2000)


class AskBody(BaseModel):
    question: str = Field(max_length=1000)
    history: list[ChatTurn] = Field(default=[], max_length=20)


class AnswerBody(BaseModel):
    text: str


def _public(url: str) -> tuple[str, str]:
    """(origin, host) of the one outside address the console may also answer to, e.g. a `tailscale serve` URL."""
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.path not in ("", "/") or u.query or u.fragment or "*" in u.netloc:
        raise ValueError(f"--public-url must look like https://machine.tailnet.ts.net[:port], not {url!r}")
    return f"https://{u.netloc.lower().removesuffix(':443')}", u.hostname


def create_app(
    root: str | Path = ".", port: int = 8787, public_url: str | list[str] | tuple[str, ...] | None = None
) -> FastAPI:
    """`public_url`: one outside address, or several (a tailnet-only one and a public Funnel one, say): each is an
    allowed Host and an allowed Origin for writes. Any of them makes the console require sign-in."""
    public_urls = [public_url] if isinstance(public_url, str) else list(public_url or [])
    public_url = public_urls[0] if public_urls else None  # sign-in and the setup token key off "served publicly"
    f = load_factory(root)
    con = db.connect_per_thread(f.path(f.spec.paths.state_db))  # request handlers run in many threads
    ops = Operator(f, con=con)
    projects.seed_default(con, f.spec)  # the first start after the upgrade: one `default` project holds what exists
    projects.apply_repos(f, con)  # repos an admin added from the console
    runs_root = f.path(f.spec.paths.runs)
    app = FastAPI(title="Software Factory console", docs_url=None, redoc_url=None)
    allowed_origins = {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    }
    app.state.log = deque(maxlen=200)
    # DNS rebinding (SEC-5): a page on another site can resolve its own name to 127.0.0.1 and read every GET (prompts,
    # diffs, transcripts). Its requests still carry its own Host header, so only loopback names are served.
    # "testserver" is Starlette's TestClient host; nothing on a network can send it to a loopback-bound server.
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    hosts = ["127.0.0.1", "localhost", "testserver"]
    outside = [_public(url) for url in public_urls]
    alerts.remember_console(con, outside[0][0] if outside else f"http://127.0.0.1:{port}")  # for links in alerts
    for origin, host in outside:
        allowed_origins.add(origin)
        if host not in hosts:
            hosts.append(host)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    import secrets

    token = secrets.token_urlsafe(24)  # new on every start; the page receives it as a SameSite=Strict cookie (SEC-5)

    from . import auth_routes
    from .integrations_routes import register as register_integrations

    # Added before guard_writes, so that one is outermost: a cross-origin or token-less write is refused (403) before
    # anyone is asked to sign in.
    auth_routes.install(app, con, public_url=public_url)  # accounts, roles and the gate every /api call passes
    register_integrations(app, con=con, f=f, wake=ops.wake)  # Jira, Sentry, git host, Slack (see auth.py)
    from .project_routes import register as register_projects

    register_projects(app, con=con, f=f, wake=ops.wake)  # projects, members, repos (rules in policy.py)

    @app.middleware("http")
    async def guard_writes(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if request.headers.get("x-factory") != "1" or (origin and origin not in allowed_origins):
                return JSONResponse({"error": "writes need X-Factory: 1 from the console's own origin"}, 403)
            if not secrets.compare_digest(request.cookies.get("factory_token", ""), token):
                return JSONResponse({"error": "reload the console: its session token is missing or stale"}, 403)
        response = await call_next(request)
        if request.cookies.get("factory_token") != token:
            response.set_cookie("factory_token", token, httponly=True, samesite="strict", path="/")
        return response

    def cost(key: str) -> float:
        return round(db.spent_usd(con, key), 4)

    def seen(request: Request) -> set[str] | None:
        """The ticket keys this caller may see, or None for every ticket (an admin, or open local mode)."""
        return projects.visible_keys(con, request.state.access)

    def only(keys: set[str] | None, column: str = "ticket") -> tuple[str, list[str]]:
        """A SQL condition keeping rows of the caller's tickets. A row of a scoring or bench run ("FACT-1~x") counts as
        its ticket's."""
        if keys is None:
            return "1", []
        marks, ks = projects.in_clause(keys)
        return f"substr({column}, 1, instr({column} || '~', '~') - 1) IN ({marks})", ks

    def who(request: Request) -> str:
        user = request.state.user
        return user["email"] if user else "console"

    def refuse(e: projects.ProjectError):
        raise HTTPException(e.status, str(e)) from None

    # ------------------------------------------------------------------ live state

    terminal = [n for n, s in f.blueprint.states.items() if s.terminal]
    not_terminal = f"state NOT IN ({','.join('?' * len(terminal))})"

    def needs_person(state: str, flags: dict) -> bool:
        """At a gate, or held after repeated errors until someone presses Retry."""
        return f.blueprint.states[state].human or retry.is_held(flags.get("error"), state)

    @app.get("/api/state")
    def state(request: Request):
        """A cheap poll target: `version` changes whenever anything happens."""
        keys = seen(request)
        v = con.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
        t = con.execute("SELECT COALESCE(MAX(id), 0) FROM transitions").fetchone()[0]
        provider = credentials.provider_enabled(con)
        return {
            "version": f"{v}.{t}",
            "runner": ops.runner_status(),
            "line": "paused" if db.get_control(con, "paused") == "1" else "running",
            "held": [x for x in db.get_control(con, "hold").split(",") if x],
            "harness": credentials.PROVIDERS[provider].harness if provider else f.spec.harness.default,
            "byo": provider,
            "waiting": [
                r["key"]
                for r in con.execute(
                    f"SELECT key, state, flags_json FROM tickets WHERE {not_terminal} ORDER BY updated_at DESC",
                    terminal,
                )
                if (keys is None or r["key"] in keys) and needs_person(r["state"], json.loads(r["flags_json"] or "{}"))
            ],
            "now": time.time(),
        }

    @app.get("/api/tickets")
    def tickets(request: Request):
        keys = seen(request)
        access = request.state.access
        names = {p["id"]: p["name"] for p in con.execute("SELECT id, name FROM projects")}
        rows = [
            r
            for r in con.execute(
                "SELECT key, title, project, repo, state, creator, work_type, paused, flags_json, created_at"
                " FROM tickets ORDER BY updated_at DESC"
            ).fetchall()
            if keys is None or r["key"] in keys
        ]
        out = []
        for r in rows:
            flags = json.loads(r["flags_json"] or "{}")
            last = con.execute(
                "SELECT from_state, to_state, why, at FROM transitions WHERE ticket = ? ORDER BY id DESC LIMIT 1",
                (r["key"],),
            ).fetchone()
            out.append(
                {
                    "key": r["key"],
                    "title": r["title"],
                    "project": r["project"],
                    "project_name": names.get(r["project"]),
                    "your_role": access.role(r["project"]),
                    "repos": projects.ticket_repo_names(con, r["key"]) or [r["repo"]],
                    "state": r["state"],
                    "human": needs_person(r["state"], flags),
                    "held": retry.is_held(flags.get("error"), r["state"]),
                    "terminal": f.blueprint.states[r["state"]].terminal,
                    "creator": r["creator"],
                    "source": flags.get("source", "tracker"),
                    "work_type": r["work_type"],
                    "paused": bool(r["paused"]),
                    "cost_usd": cost(r["key"]),
                    "pr": flags.get("pr"),
                    "draft": bool(flags.get("draft")),
                    # the last thing that happened to it (intake touches updated_at on every poll)
                    "updated_at": last["at"] if last else r["created_at"],
                    "created_at": r["created_at"],
                    "last": dict(last) if last else None,
                }
            )
        return out

    @app.get("/api/tickets/{key}")
    def ticket(key: str, request: Request):
        r = con.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
        if r is None:
            raise HTTPException(404, f"no ticket {key}")
        flags = json.loads(r["flags_json"] or "{}")
        try:
            comments = [
                {"id": c.id, "author": c.author, "body": c.body, "at": c.created, "bot": c.author == ops.tracker.bot}
                for c in ops.tracker.comments(key)
            ]
        except Exception:
            comments = []
        preds = [
            {
                "round": p["round"],
                "qno": p["qno"],
                "question": p["question"],
                # sealed: the prediction is shown only after the creator has answered (R5.1)
                "predicted": p["predicted"] if p["actual"] is not None else None,
                "confidence": p["confidence"] if p["actual"] is not None else None,
                "actual": p["actual"],
                "matched": p["matched"],
                "leading": bool(p["leading"]),
                "sealed_hash": p["sealed_hash"][:12],
            }
            for p in con.execute("SELECT * FROM predictions WHERE ticket = ? ORDER BY round, qno", (key,))
        ]
        runs = [
            {
                **{k: x[k] for k in ("id", "agent", "stage", "attempt", "model", "tokens_in", "tokens_out")},
                "tokens_cached": x["tokens_cached"],
                "cost_usd": round(x["cost_usd"], 5),
                "seconds": x["duration_s"],
                "status": x["status"],
                "at": x["started_at"],
            }
            for x in con.execute("SELECT * FROM runs WHERE ticket = ? ORDER BY id", (key,))
        ]
        d = runs_root / key
        artifacts = (
            sorted(str(p.relative_to(d)) for p in d.glob("*") if p.is_file() and p.suffix in (".md", ".json", ".patch"))
            if d.exists()
            else []
        )
        pname = con.execute("SELECT name FROM projects WHERE id = ?", (r["project"],)).fetchone()
        return {
            "key": key,
            "project": r["project"],
            "project_name": pname["name"] if pname else None,
            "repos": projects.ticket_repo_names(con, key) or [r["repo"]],
            "your_role": request.state.access.role(r["project"]),  # what this person may do here: the buttons follow it
            "title": r["title"],
            "description": r["description"],
            "state": r["state"],
            "human": f.blueprint.states[r["state"]].human,
            "creator": r["creator"],
            "type": r["issue_type"],
            "work_type": r["work_type"],
            "size": r["size"],
            "round": r["round"],
            "paused": bool(r["paused"]),
            "cost_usd": cost(key),
            "spec": json.loads(r["spec_json"]) if r["spec_json"] else None,
            "plan": json.loads(r["plan_json"]) if r["plan_json"] else None,
            "flags": {k: v for k, v in flags.items() if k not in HIDDEN_FLAGS},
            "transitions": [
                dict(x)
                for x in con.execute(
                    "SELECT from_state, to_state, why, at FROM transitions WHERE ticket = ? ORDER BY id", (key,)
                )
            ],
            "runs": runs,
            "predictions": preds,
            "comments": comments,
            "scores": [
                {**dict(s), "evidence": json.loads(s["evidence_json"])}
                for s in con.execute(
                    "SELECT scorer, score, threshold, passed, reason, evidence_json, cost_usd FROM scores"
                    " WHERE ticket = ? ORDER BY scorer",
                    (key,),
                )
            ],
            "notes": [
                dict(n)
                for n in con.execute(
                    "SELECT id, note, by, at, read_at, read_by FROM steer_notes WHERE ticket = ? ORDER BY id", (key,)
                )
            ],
            "events": [
                {"kind": e["kind"], "at": e["at"], "detail": json.loads(e["detail"])}
                for e in con.execute(
                    "SELECT kind, detail, at FROM events WHERE ticket = ? ORDER BY id DESC LIMIT 60", (key,)
                )
            ],
            "artifacts": artifacts,
            "hook_runs": hook_runs(con, key, 50),
            "mission": mission_view(con, key),
        }

    def ticket_dir(key: str) -> Path:
        """runs/<key>, only for a ticket the factory knows, and only when it really sits under runs/."""
        if not con.execute("SELECT 1 FROM tickets WHERE key = ?", (key,)).fetchone():
            raise HTTPException(404, "not found")
        d = (runs_root / key).resolve()
        if d.parent != runs_root.resolve():
            raise HTTPException(404, "not found")
        return d

    @app.get("/api/tickets/{key}/runs/{agent}/{attempt}")
    def run_record(key: str, agent: str, attempt: int):
        base = ticket_dir(key)
        d = (base / agent / str(attempt)).resolve()
        if base not in d.parents or not d.is_dir():
            raise HTTPException(404, "no such run")
        out = {}
        for name in ("input.json", "output.json", "output.invalid.json", "usage.json", "error.txt"):
            p = d / name
            if p.exists():
                out[name] = _text(p)
        tp = d / "transcript.jsonl"
        out["transcript"] = [json.loads(line) for line in _text(tp).splitlines() if line.strip()] if tp.exists() else []
        sp = d / "system_prompt.md"
        out["system_prompt"] = _text(sp) if sp.exists() else ""
        return out

    @app.get("/api/tickets/{key}/artifact")
    def artifact(key: str, path: str):
        return {"path": path, "text": _text(_guard(ticket_dir(key), path))}

    @app.get("/api/tickets/{key}/changes")
    def ticket_changes(key: str):
        """The code change as files and numbered lines, for the Changes tab. {files: []} before the first verify."""
        return changes.parse(changes.patch_of(ticket_dir(key)) or "")

    # ------------------------------------------------------------------ the line

    @app.get("/api/blueprint")
    def blueprint(request: Request):
        keys = seen(request)
        bp = f.blueprint
        lay = layout(f)
        counts: dict[str, list[dict]] = {}
        for r in con.execute(
            "SELECT t.key, t.title, t.state, t.paused FROM tickets t LEFT JOIN"
            " (SELECT ticket, MAX(at) AS moved FROM transitions GROUP BY ticket) m ON m.ticket = t.key"
            " ORDER BY m.moved DESC"
        ):
            if keys is not None and r["key"] not in keys:
                continue
            counts.setdefault(r["state"], []).append(
                {"key": r["key"], "title": r["title"], "paused": bool(r["paused"])}
            )
        cond, args = only(keys)
        recent = [
            dict(x)
            for x in con.execute(
                f"SELECT id, ticket, from_state, to_state, why, at FROM transitions WHERE {cond}"
                " ORDER BY id DESC LIMIT 24",
                args,
            )
        ]
        return {
            "start": bp.start,
            "states": {
                n: {
                    "desc": s.desc,
                    "human": s.human,
                    "terminal": s.terminal,
                    "global": s.global_,
                    "built": bool(s.handler or s.terminal or s.global_),
                }
                for n, s in bp.states.items()
            },
            "transitions": [{"from": t.from_, "to": t.to, "when": t.when} for t in bp.transitions],
            "layout": lay,
            "tickets": counts,
            "recent": recent,
        }

    # ------------------------------------------------------------------ dashboard

    @app.get("/api/metrics")
    def metrics(request: Request):
        keys = seen(request)
        cond, args = only(keys)
        m = M.compute(con, keys=keys)
        by_agent = [
            dict(r)
            for r in con.execute(
                "SELECT agent, model, COUNT(*) AS calls, SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out,"
                " SUM(tokens_cached) AS tokens_cached, ROUND(SUM(cost_usd), 5) AS cost_usd FROM runs"
                f" WHERE ticket NOT LIKE '%~%' AND {cond} GROUP BY agent, model ORDER BY cost_usd DESC",
                args,
            )
        ]
        by_day = [
            dict(r)
            for r in con.execute(
                "SELECT date(started_at, 'unixepoch', 'localtime') AS day, ROUND(SUM(cost_usd), 5) AS cost_usd,"
                f" COUNT(*) AS calls FROM runs WHERE {cond} GROUP BY day ORDER BY day",
                args,
            )
        ]
        by_ticket = [
            {
                "key": p["key"],
                "cost": round(p["cost"], 4),
                "state": p["state"],
                "questions": p["questions"],
                "rework": p["rework"],
                "merged": p["merged"],
            }
            for p in m["per_ticket"]
        ]
        return {
            **{k: v for k, v in m.items() if k != "per_ticket"},
            "by_agent": by_agent,
            "by_day": by_day,
            "by_ticket": by_ticket,
            "budget": f.spec.budget_usd,
        }

    @app.get("/api/scorers")
    def scorers(request: Request):
        keys = seen(request)
        cond, args = only(keys)
        defs = [
            {
                "name": s.name,
                "title": s.title,
                "kind": s.kind,
                "threshold": s.threshold,
                "owner": s.owner,
                "desc": s.desc,
                "improves": s.improves,
            }
            for s in f.scorers.values()
        ]
        scores = [
            {**dict(r), "evidence": json.loads(r["evidence_json"])}
            for r in con.execute(
                "SELECT ticket, scorer, score, threshold, passed, reason, evidence_json, cost_usd, at FROM scores"
                f" WHERE {cond} ORDER BY at DESC",
                args,
            )
        ]
        # how the factory improves itself is about the whole factory, not one project
        improvements = (
            [dict(r) for r in con.execute("SELECT * FROM improvements ORDER BY id DESC")] if keys is None else []
        )
        shown = ("id", "text", "kind", "creator", "repo", "status", "helped", "used", "source_ticket")  # no embedding
        lessons = [
            dict(r)
            for r in con.execute(f"SELECT {', '.join(shown)} FROM lessons ORDER BY id DESC")
            if keys is None or (r["source_ticket"] or "").split("~")[0] in keys
        ]
        return {"scorers": defs, "scores": scores, "improvements": improvements, "lessons": lessons}

    @app.get("/api/benchmarks")
    def benchmarks():
        out_dir = f.path(f.spec.benchmarks.out)
        runs = []
        if out_dir.exists():
            for d in sorted(out_dir.iterdir(), reverse=True):
                p = d / "results.json"
                if p.exists():
                    data = json.loads(p.read_text())
                    if data.get("suite") == "gate":
                        continue
                    runs.append(
                        {
                            "run_id": data["run_id"],
                            "suite": data["suite"],
                            "stage": data["stage"],
                            "scripted": data.get("scripted"),
                            "summary": data["summary"],
                            "variants": data.get("variants", []),
                            "winner": bench.winner(data),
                            "figure": benchviz.figure(data),
                        }
                    )
        return {
            "runs": runs,
            "cases": [
                {"key": c["key"], "title": c["title"], "oracle": c["oracle_tests"], "base": c["base_sha"][:10]}
                for c in bench.list_cases(f)
            ],
        }

    # ------------------------------------------------------------------ the definition (read-only)

    @app.get("/api/definition")
    def definition():
        files = ["factory.yaml"]
        for d in DEFINITION_DIRS:
            base = f.root / d
            if base.exists():
                files += sorted(
                    str(p.relative_to(f.root)) for p in base.rglob("*") if p.is_file() and p.suffix in (".yaml", ".md")
                )
        return {
            "files": files,
            "summary": {
                "states": len(f.blueprint.states),
                "transitions": len(f.blueprint.transitions),
                "agents": len(f.agents),
                "scorers": len(f.scorers),
                "skills": len(f.skills),
            },
            "agents": [
                {
                    "role": a.role,
                    "title": a.title,
                    "model": a.model,
                    "stages": a.stages,
                    "skills": a.skills,
                    "tools": a.tools,
                }
                for a in f.agents.values()
            ],
        }

    @app.get("/api/definition/file")
    def definition_file(path: str):
        if path != "factory.yaml" and not any(path.startswith(d + "/") for d in DEFINITION_DIRS):
            raise HTTPException(404, "not part of the definition")
        return {"path": path, "text": _text(_guard(f.root, path))}

    # ------------------------------------------------------------------ actions

    def act(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'\"")) from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    def act_ok(fn, *a, refused: int = 400, **kw):
        """`act`, for an operator action that answers {"ok": False, "error": ...} when it refuses."""
        r = act(fn, *a, **kw)
        if not r["ok"]:
            raise HTTPException(refused, r["error"])
        return r

    @app.post("/api/tickets")
    def start(body: StartBody, request: Request):
        access = request.state.access
        key = body.key.strip().upper()
        project = projects.project_for_key(con, key) if key else (body.project.strip() or None)
        if project is None and not key:  # no project named: the only one the caller may start work in
            ids = sorted(p for p, role in access.roles.items() if projects.RANK[role] >= projects.RANK["operator"])
            project = ids[0] if len(ids) == 1 else None
            if project is None and not access.everything:
                raise HTTPException(400, "choose the project this ticket is for")
        try:
            if project is not None:
                projects.require_project(con, access, project, "operator")
            elif not access.everything:
                raise projects.ProjectError(f"no ticket {key}", 404)  # a key no project owns: admins only
        except projects.ProjectError as e:
            refuse(e)
        return act_ok(
            ops.start_ticket,
            key=body.key or None,
            title=body.title or None,
            description=body.description,
            reporter=body.reporter,
            source="console",
            project=project,
        )

    @app.post("/api/tickets/{key}/steer")
    def steer(key: str, body: NoteBody):
        return act_ok(ops.steer, key, body.note, by="console")

    @app.post("/api/tickets/{key}/answer")
    def answer(key: str, body: AnswerBody):
        return act(ops.answer, key, body.text)

    @app.post("/api/tickets/{key}/pause")
    def pause(key: str):
        return act(ops.pause, key)

    @app.post("/api/tickets/{key}/resume")
    def resume(key: str):
        return act(ops.resume, key)

    @app.get("/api/releases")
    def releases_view():
        return {"releases": ops.releases(), "incidents": ops.incidents()}

    @app.get("/api/recipes")
    def recipes_view():
        return ops.recipes()

    @app.get("/api/tickets/{key}/versions")
    def artifact_versions(key: str):
        return act(ops.artifacts, key)

    @app.post("/api/tickets/{key}/artifacts/{kind}/{version}/comments")
    def artifact_comment(key: str, kind: str, version: int, body: CommentBody):
        return act(ops.comment_artifact, key, kind, version, body.line, body.type, body.body, by="console")

    @app.get("/api/charters")
    def charters_view():
        return ops.charters()

    @app.post("/api/charters/{name}/{what}")
    def charter_action(name: str, what: str):
        if what not in ("pause", "resume"):
            raise HTTPException(404, "pause or resume")
        return act(ops.charter_set, name, what == "resume")

    @app.get("/api/hooks")
    def hooks_view(request: Request, ticket: str | None = None):
        access = request.state.access
        try:
            if ticket:
                projects.require_ticket(con, access, ticket, "viewer")
            elif not access.everything:
                raise projects.ProjectError("only an admin can list every hook run", 403)
            out = ops.hooks(ticket)
        except projects.ProjectError as e:
            refuse(e)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        if ticket and not access.everything:  # other projects' held tickets and repos' hooks are not theirs to see
            mine = set(projects.ticket_repo_names(con, ticket))
            out["held"] = [h for h in out["held"] if h["key"] == ticket]
            out["declared"] = [
                d for d in out["declared"] if d["scope"] == "factory" or any(r in d["scope"] for r in mine)
            ]
        return out

    @app.post("/api/tickets/{key}/hooks/retry")
    def hooks_retry(key: str):
        return act_ok(ops.retry_hooks, key, by="console")

    @app.post("/api/tickets/{key}/tpm-note")
    def tpm_note(key: str, body: NoteBody):
        return act_ok(ops.tpm_note, key, body.note, by="console")

    @app.post("/api/hold/release")
    def release_hold():
        held = [x for x in db.get_control(con, "hold").split(",") if x]
        db.set_control(con, "hold", "")
        ops.wake()
        return {"ok": True, "released": held}

    @app.post("/api/line/{what}")
    def line(what: str):
        if what not in ("pause", "resume"):
            raise HTTPException(404, "pause or resume")
        return ops.pause() if what == "pause" else ops.resume()

    # ------------------------------------------------------------------ bring your own API key

    def byo_view() -> dict:
        b = f.spec.budget_usd
        return {**credentials.status(con), "budget": {"ticket": b["hard"], "daily": b.get("daily")}}

    @app.get("/api/byo")
    def byo():
        return byo_view()

    @app.post("/api/byo")
    def byo_set(body: ByoBody):
        """Store a key (if one is sent) in this computer's keychain and switch "use my own key" on or off. The reply is
        the same status the GET gives: it carries the last four characters of a key, never the key."""
        try:
            if body.key:
                if not body.provider:
                    raise credentials.KeyProblem("say which provider the key is for")
                credentials.save(con, body.provider, body.key)
            credentials.set_enabled(con, body.enabled, body.provider)
        except credentials.KeyProblem as e:
            raise HTTPException(400, str(e)) from None
        db.event(con, None, "byo_key", time.time(), enabled=body.enabled, provider=body.provider or "")
        ops.wake()
        return byo_view()

    @app.post("/api/byo/{provider}/test")
    def byo_test(provider: str):
        """Does the stored key work, for the models the agents use? Free: it lists models, it calls none."""
        used = {a.model for a in f.agents.values()}
        tiers = f.spec.harness.gemini if provider == "gemini" else f.spec.models
        try:
            return credentials.test_key(provider, sorted({m.id for t, m in tiers.items() if t in used}))
        except credentials.KeyProblem as e:
            raise HTTPException(400, str(e)) from None

    @app.delete("/api/byo/{provider}")
    def byo_forget(provider: str):
        try:
            credentials.forget(con, provider)
        except credentials.KeyProblem as e:
            raise HTTPException(404, str(e)) from None
        db.event(con, None, "byo_key_removed", time.time(), provider=provider)
        return byo_view()

    @app.get("/api/knowledge")
    def knowledge():
        return ops.kb_list()

    @app.post("/api/knowledge")
    def knowledge_add(body: UploadBody):
        import base64
        import binascii

        if len(body.content_b64) > rag.MAX_BYTES * 4 // 3 + 16:
            raise HTTPException(413, f"the limit is {rag.MAX_BYTES / 1e6:.0f} MB")
        try:
            data = base64.b64decode(body.content_b64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise HTTPException(400, "content_b64 is not valid base64") from e
        return act_ok(ops.kb_add, body.name, data, by="console")

    @app.delete("/api/knowledge/{doc}")
    def knowledge_remove(doc: int):
        return act_ok(ops.kb_remove, doc, refused=404)

    @app.post("/api/knowledge/search")
    def knowledge_search(body: QueryBody):
        return act(ops.kb_search, body.query)

    @app.post("/api/knowledge/reindex")
    def knowledge_reindex():
        return act(ops.kb_reindex)

    @app.post("/api/guardrails/preview")
    def guardrails_preview(body: QueryBody):
        return act(ops.guard_preview, body.text)

    def finding_repo(request: Request, kind: str, fid: int) -> str:
        """The finding's repo, when the person may act there. One in another project does not exist for them."""
        repo = security_view.repo_of(con, kind, fid)
        read, act_on = (projects.repos_for(con, request.state.access, need) for need in ("viewer", "operator"))
        if repo is None or (read is not None and repo not in read):
            raise HTTPException(404, f"no finding {fid}")
        if act_on is not None and repo not in act_on:
            raise HTTPException(403, "your role in this project cannot do that")
        return repo

    @app.get("/api/security")
    def security(request: Request):
        access = request.state.access
        read, act_on = (projects.repos_for(con, access, need) for need in ("viewer", "operator"))
        v = security_view.view(f, con, time.time(), read, seen(request))
        return {**v, "can_act": sorted(f.spec.repos if act_on is None else act_on)}

    @app.post("/api/security/scan")
    def security_scan(request: Request):
        repos = projects.repos_for(con, request.state.access, "operator")
        if repos is not None and not repos:
            raise HTTPException(403, "your role cannot start a scan")
        started = security_view.request_scan(con, by=who(request), repos=repos)
        ops.wake()
        return {"ok": True, "already_asked": not started}

    @app.get("/api/security/proof/{fid}")
    def security_proof(fid: int, request: Request):
        finding_repo(request, "attack", fid)
        return security_view.proof(f, con, fid, by=who(request), now=time.time())

    @app.post("/api/security/ask")
    def security_ask(body: AskBody, request: Request):
        if len(body.question.strip()) < 3:
            raise HTTPException(400, "ask a question first")
        repos = projects.repos_for(con, request.state.access, "operator")  # an answer costs a model call
        if repos is not None and not repos:
            raise HTTPException(403, "your role cannot ask")
        ctx = HarnessContext(f, con, make_harness(f))
        try:
            return security_view.ask(ctx, body.question, [m.model_dump() for m in body.history], repos, seen(request))
        except (RealCallsDisabled, DailyBudgetExceeded, AgentOutputInvalid) as e:
            raise HTTPException(409, str(e)) from None

    @app.post("/api/security/source/{fid}/dismiss")
    def security_dismiss(fid: int, body: ReasonBody, request: Request):
        finding_repo(request, "source", fid)
        try:
            source_review.dismiss(con, fid, body.reason, by=who(request))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"ok": True}

    @app.post("/api/security/source/{fid}/file")
    def security_file(fid: int, request: Request):
        finding_repo(request, "source", fid)
        try:
            key = source_review.file_ticket(f, con, ops.tracker, fid, request.state.access)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        ops.wake()
        return {"ok": True, "ticket": key}

    @app.get("/api/log")
    def log():
        return list(app.state.log)

    # ------------------------------------------------------------------ the UI

    # One app on one port: a single page that shows the overview at / and the console at /console/; its API at /api/.
    def _file(base: Path, path: str):
        p = (base / path).resolve()
        return p if path and p.is_file() and base.resolve() in p.parents else None

    def _send(p: Path):
        # Pages are revalidated on every visit, so a browser never keeps showing an old page after an update (the
        # console used to live at /); their assets have hashed names and can be cached as usual.
        return FileResponse(p, headers={"Cache-Control": "no-cache"} if p.suffix == ".html" else None)

    if (STATIC / "index.html").exists():
        app.mount("/assets", HashedFiles(directory=STATIC / "assets"), name="assets")

        @app.get("/console")
        def console_bare():
            return RedirectResponse("/console/", status_code=308)

        @app.get("/console/{path:path}")
        def console_spa(path: str):
            return _send(_file(STATIC, path) or STATIC / "index.html")

        @app.get("/{path:path}")
        def site(path: str):
            if hit := _file(STATIC, path):
                return _send(hit)
            if path == "":
                return _send(STATIC / "index.html")
            raise HTTPException(404, "not found")

    return app


def serve(
    root: str | Path = ".",
    port: int = 8787,
    run: bool = False,
    step_delay: float | None = None,
    public_url: str | list[str] | None = None,
) -> None:
    import uvicorn

    app = create_app(root, port, public_url)
    if run:
        from ..cli import run_loop
        from ..harness import make_harness
        from ..orchestrator import Orchestrator
        from ..tracker import make_tracker

        f = load_factory(root)
        rcon = db.connect(f.path(f.spec.paths.state_db))  # the runner's own connection
        db.set_control(rcon, "step_delay", str(step_delay or 0))  # every start sets it: demo pacing never sticks
        from ..cli import with_workers

        orch = with_workers(Orchestrator(f, rcon, make_tracker(f), make_harness(f), notify=alerts.Alerts(f)))
        stopping = {"now": False}

        def logline(*a):
            line = " ".join(str(x) for x in a)
            app.state.log.append(line)
            print(line, flush=True)

        threading.Thread(
            target=run_loop, args=(orch, f.spec.tracker.poll_minutes * 60, stopping, logline), daemon=True
        ).start()
    print(
        f"Software Factory: http://127.0.0.1:{port}/  ·  console: http://127.0.0.1:{port}/console/"
        f"  (runner {'in this process' if run else 'separate'})"
    )
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)


if __name__ == "__main__":  # pragma: no cover
    serve(os.environ.get("FACTORY_ROOT", "."))
