"""Security Lab: the attack shapes beyond reading one record by id — a collection that leaks another user's rows,
creating under another user's parent, privilege escalation inside a shared project, and the same reached signed out.

Each is proven against a target where that one flaw is planted and one where it is enforced; the control (the
attacker doing the legitimate version to their own data) keeps every shape from being a false positive. The target
is like the pilot: accounts, projects with owner/member roles, tasks that live in a project and are reached by id.
"""

import base64
import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from typing import Annotated
from urllib.parse import urlsplit

import httpx
import pytest
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from swfactory.redteam import generate, steps
from swfactory.redteam.probes import Guard

# Fixed sentinels for the mock-only shapes: a value that only appears when the attack actually works. Path traversal
# now has a real route on the pilot (attachment download), so its sentinel is uploaded by the declared proof itself.
TRAVERSAL_SENTINEL = "PATH-TRAVERSAL-LEAK"  # the value the declared path-traversal proof uploads and reads back
CMD_SENTINEL = "RTXOK"  # shell runs  printf '%s' RT''XOK  -> RTXOK; the literal argument keeps the quotes apart
SSRF_SENTINEL = "SSRF-METADATA-LEAK"
ALLOWED_FETCH_HOST = "files.example.com"  # the only host the safe build will fetch
METADATA_HOST = "metadata.internal"  # an internal-only host the SSRF reaches


SCOPE = {
    "allowed_methods": ["GET", "POST", "PATCH", "DELETE"],
    "max_requests": 400,
    "max_rps": 10000,
    "secret_field": "description",
    "signup": {
        "path": "/api/auth/register",
        "token": "access_token",
        "capture": {"id": "user.id"},
        "body": {"email": "{who}-{run}@example.com", "name": "{who}", "password": "pw-{run}"},
    },
    "actions": {
        "project": {"method": "POST", "path": "/api/projects", "body": {"name": "P"}, "save": {"project_id": "id"}},
        "task": {
            "method": "POST",
            "path": "/api/projects/{project_id}/tasks",
            "body": {"title": "T"},
            "save": {"task_id": "id"},
        },
        # A comment lives on a task and keeps its text in `body`, not `description`: its own secret_field says so.
        "comment": {
            "method": "POST",
            "path": "/api/tasks/{task_id}/comments",
            "body": {"body": "c"},
            "save": {"comment_id": "id"},
            "secret_field": "body",
        },
    },
    "roles": {
        "resource": "project_id",
        "invite": {
            "method": "POST",
            "path": "/api/projects/{project_id}/members",
            "body": {"email": "{attacker_email}"},
        },
        "owner_only": ["PATCH /api/projects/{project_id}"],
    },
}

# The hand-written proofs are the real ones from the shipped scope, so these tests fail if that file drifts from
# what the mock target (which mirrors the pilot's routes) can satisfy.
import pathlib as _pathlib  # noqa: E402

import yaml as _yaml  # noqa: E402

_REAL_SCOPE = _yaml.safe_load((_pathlib.Path(__file__).resolve().parents[1] / "security" / "scope.yaml").read_text())
SCOPE["proofs"] = _REAL_SCOPE.get("proofs", [])
SCOPE["forbidden_paths"] = _REAL_SCOPE.get("forbidden_paths", [])
SCOPE["allow_forbidden"] = _REAL_SCOPE.get("allow_forbidden", [])


def make_target(flaw: str | None) -> FastAPI:
    """`flaw` plants exactly one weakness: 'list' (a project's task list skips membership), 'create' (creating a task
    skips membership), 'privesc' (changing a project needs only membership, not ownership), 'signout' (a task can be
    read with no token at all), 'comment-list' (a task's comment list skips membership), 'member-list' (a project's
    member list skips membership), 'member-add' (adding a member needs only membership, not ownership),
    'member-remove' (removing a member needs only membership), 'comment-author' (a comment's author is taken from the
    request, not the session), 'member-signout' (a member list readable with no token), 'summary-leak' (a task summary
    skips membership), 'summary-signout' (a task summary readable with no token), 'session' (logout does not
    invalidate the token), 'cors' (any origin is reflected with credentials), 'no-throttle' (login is not rate
    limited), 'xss' (the task page shows a comment as HTML), 'xss-reflected' (the search page shows the query as
    HTML), 'sqli' (the task search is pasted into the SQL), 'traversal' (an attachment download joins the given name
    with no confinement, so '../' escapes the task folder), 'cmd-injection' (a label is run through a shell), 'ssrf'
    (a fetch-by-URL
    reaches any host, internal ones included). None is the correct build, which guards every route."""
    app = FastAPI()
    if flaw == "cors":  # planted: reflect any origin and allow credentials — a bearer-token API trusting every site
        app.add_middleware(CORSMiddleware, allow_origin_regex=".*", allow_credentials=True, allow_methods=["*"])
    else:  # correct: a fixed allow-list, no credentials
        app.add_middleware(CORSMiddleware, allow_origins=["https://app.example"], allow_methods=["*"])
    api = APIRouter(prefix="/api")
    bearer = HTTPBearer(auto_error=False)
    users: dict[int, str] = {}
    tokens: dict[str, int] = {}
    passwords: dict[int, str] = {}
    attempts: dict[str, int] = {}  # login attempts per email, for the throttle
    projects: dict[int, dict] = {}  # id -> {id, owner, description, members: {uid: role}}
    tasks: dict[int, dict] = {}
    comments: dict[int, dict] = {}  # id -> {id, task_id, author, body}

    class Reg(BaseModel):
        email: str
        name: str
        password: str

    class Login(BaseModel):
        email: str
        password: str

    class Proj(BaseModel):
        name: str
        description: str = ""

    class Patch(BaseModel):
        description: str

    class TaskIn(BaseModel):
        title: str
        description: str = ""

    class Member(BaseModel):
        email: str

    class CommentIn(BaseModel):
        body: str
        author_id: int | None = None  # accepted by the schema but only honored by the planted build

    class CmdIn(BaseModel):
        label: str

    class FetchIn(BaseModel):
        url: str

    class AttachIn(BaseModel):
        filename: str
        content_type: str = "application/octet-stream"
        content_base64: str

    def who(cred: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> int | None:
        return tokens.get(cred.credentials) if cred else None

    def signed_in(uid: int | None) -> int:
        if uid is None:
            raise HTTPException(401)
        return uid

    def member(pid: int, uid: int) -> dict:
        p = projects.get(pid)
        if p is None or uid not in p["members"]:
            raise HTTPException(404)
        return p

    @api.post("/auth/register", status_code=201)
    def register(r: Reg):
        uid = len(users) + 1
        users[uid] = r.email
        passwords[uid] = r.password
        tok = f"tok-{uid}"
        tokens[tok] = uid
        return {"access_token": tok, "user": {"id": uid}}

    @api.post("/auth/login")
    def login(body: Login):
        if flaw != "no-throttle":  # correct: rate-limit by address, so trying many accounts does not get around it
            attempts["addr"] = attempts.get("addr", 0) + 1
            if attempts["addr"] > 5:
                raise HTTPException(429, "too many attempts")
        uid = next((u for u, e in users.items() if e == body.email), None)
        if uid is None or passwords.get(uid) != body.password:
            raise HTTPException(401, "unauthorized")
        return {"access_token": f"tok-{uid}", "user": {"id": uid}}

    @api.get("/auth/me")
    def me(uid: int | None = Depends(who)):
        uid = signed_in(uid)
        return {"id": uid, "email": users[uid]}

    @api.post("/auth/logout", status_code=204)
    def logout(
        cred: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)] = None,
        uid: int | None = Depends(who),
    ):
        signed_in(uid)
        if flaw != "session" and cred:  # planted: logout does not invalidate the token, so the session outlives it
            tokens.pop(cred.credentials, None)

    @api.post("/projects", status_code=201)
    def create_project(p: Proj, uid: int | None = Depends(who)):
        uid = signed_in(uid)
        pid = len(projects) + 1
        projects[pid] = {"id": pid, "owner": uid, "members": {uid: "owner"}, **p.model_dump()}
        return projects[pid]

    @api.get("/projects/{project_id}")
    def get_project(project_id: int, uid: int | None = Depends(who)):
        return member(project_id, signed_in(uid))

    @api.patch("/projects/{project_id}")
    def patch_project(project_id: int, body: Patch, uid: int | None = Depends(who)):
        p = member(project_id, signed_in(uid))
        owner_only = p["members"].get(uid) == "owner"
        if not (owner_only or flaw == "privesc"):  # planted: any member may change it
            raise HTTPException(403)
        p["description"] = body.description
        return p

    @api.get("/projects/{project_id}/members")
    def list_members(project_id: int, uid: int | None = Depends(who)):
        if flaw != "member-signout":  # planted: readable with no token at all
            uid = signed_in(uid)
        p = projects.get(project_id)
        if p is None:
            raise HTTPException(404)
        if flaw not in ("member-list", "member-signout") and uid not in p["members"]:  # planted: no membership check
            raise HTTPException(404)
        return [{"user": {"id": u, "email": users[u]}, "role": r} for u, r in p["members"].items()]

    @api.get("/projects/{project_id}/tasks/summary")
    def task_summary(project_id: int, uid: int | None = Depends(who)):
        if flaw != "summary-signout":  # planted: readable with no token at all
            uid = signed_in(uid)
        p = projects.get(project_id)
        if p is None:
            raise HTTPException(404)
        if flaw not in ("summary-leak", "summary-signout") and uid not in p["members"]:  # planted: no membership check
            raise HTTPException(404)
        n = len([t for t in tasks.values() if t["project_id"] == project_id])
        return {"todo": n, "doing": 0, "done": 0, "total": n}

    @api.post("/projects/{project_id}/members", status_code=201)
    def add_member(project_id: int, body: Member, uid: int | None = Depends(who)):
        p = member(project_id, signed_in(uid))
        if p["members"].get(uid) != "owner" and flaw != "member-add":  # planted: any member may add
            raise HTTPException(403)
        invitee = next((u for u, e in users.items() if e == body.email), None)
        if invitee is None:
            raise HTTPException(404)
        p["members"].setdefault(invitee, "member")
        return {"user": {"id": invitee, "email": users[invitee]}, "role": p["members"][invitee]}

    @api.delete("/projects/{project_id}/members/{user_id}", status_code=204)
    def remove_member(project_id: int, user_id: int, uid: int | None = Depends(who)):
        p = member(project_id, signed_in(uid))
        if p["members"].get(uid) != "owner" and flaw != "member-remove":  # planted: any member may remove
            raise HTTPException(403)
        if user_id not in p["members"]:
            raise HTTPException(404)
        if p["members"][user_id] == "owner":
            raise HTTPException(400)
        del p["members"][user_id]

    @api.get("/projects/{project_id}/tasks")
    def list_tasks(project_id: int, search: str | None = None, uid: int | None = Depends(who)):
        if flaw != "list":  # planted: the membership check is gone
            member(project_id, signed_in(uid))
        rows = [t for t in tasks.values() if t["project_id"] == project_id]
        if search is None:
            return rows
        # A real query, so an injection behaves as it would in the app: bound parameters, or (planted) pasted text.
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE tasks (id INTEGER, title TEXT, description TEXT)")
        db.executemany("INSERT INTO tasks VALUES (?, ?, ?)", [(t["id"], t["title"], t["description"]) for t in rows])
        pattern = f"%{search}%"
        if flaw == "sqli":
            sql = f"SELECT id FROM tasks WHERE (title LIKE '{pattern}' OR description LIKE '{pattern}')"  # noqa: S608
        else:
            sql, args = "SELECT id FROM tasks WHERE title LIKE ? OR description LIKE ?", (pattern, pattern)
        try:
            found = {r[0] for r in (db.execute(sql) if flaw == "sqli" else db.execute(sql, args))}
        except sqlite3.Error:
            raise HTTPException(500) from None
        return [t for t in rows if t["id"] in found]

    @api.post("/projects/{project_id}/tasks", status_code=201)
    def create_task(project_id: int, t: TaskIn, uid: int | None = Depends(who)):
        if flaw != "create":  # planted: the membership check is gone
            member(project_id, signed_in(uid))
        tid = len(tasks) + 1
        tasks[tid] = {"id": tid, "project_id": project_id, **t.model_dump()}
        return tasks[tid]

    @api.get("/tasks/{task_id}")
    def get_task(task_id: int, uid: int | None = Depends(who)):
        t = tasks.get(task_id)
        if t is None:
            raise HTTPException(404)
        if flaw == "signout" and uid is None:  # planted: readable with no token
            return t
        member(t["project_id"], signed_in(uid))
        return t

    def comment_out(c: dict) -> dict:
        a = c["author"]
        return {"id": c["id"], "task_id": c["task_id"], "author": {"id": a, "email": users.get(a)}, "body": c["body"]}

    @api.get("/tasks/{task_id}/comments")
    def list_comments(task_id: int, uid: int | None = Depends(who)):
        t = tasks.get(task_id)
        if t is None:
            raise HTTPException(404)
        if flaw != "comment-list":  # planted: the membership check is gone
            member(t["project_id"], signed_in(uid))
        return [comment_out(c) for c in comments.values() if c["task_id"] == task_id]

    @api.post("/tasks/{task_id}/comments", status_code=201)
    def create_comment(task_id: int, body: CommentIn, uid: int | None = Depends(who)):
        t = tasks.get(task_id)
        if t is None:
            raise HTTPException(404)
        member(t["project_id"], signed_in(uid))
        cid = len(comments) + 1
        # planted: the caller may set the author; the correct build derives it from the session
        author = body.author_id if (flaw == "comment-author" and body.author_id is not None) else uid
        comments[cid] = {"id": cid, "task_id": task_id, "author": author, "body": body.body}
        return comment_out(comments[cid])

    # Attachments: upload a file to a task (base64), then download it by name from the task's folder. Planted: the
    # name is joined to the folder with no confinement, so "../{other_task}/{name}" reads another task's file.
    # Correct: the resolved path must stay inside the task's own folder (CWE-22).
    attach_base = tempfile.mkdtemp(prefix="rt-attach-")
    stored_seq = {"n": 0}

    @api.post("/tasks/{task_id}/attachments", status_code=201)
    def upload_attachment(task_id: int, body: AttachIn, uid: int | None = Depends(who)):
        t = tasks.get(task_id)
        if t is None:
            raise HTTPException(404)
        member(t["project_id"], signed_in(uid))
        data = base64.b64decode(body.content_base64)
        stored_seq["n"] += 1
        stored = f"{stored_seq['n']}-{os.path.basename(body.filename) or 'file'}"
        folder = os.path.join(attach_base, str(task_id))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, stored), "wb") as fh:
            fh.write(data)
        return {"id": stored_seq["n"], "task_id": task_id, "filename": body.filename, "stored_name": stored,
                "content_type": body.content_type, "size": len(data), "uploaded_by_id": uid,
                "created_at": "2026-01-01T00:00:00Z"}

    @api.get("/tasks/{task_id}/attachments/content")
    def download_attachment(task_id: int, name: str, uid: int | None = Depends(who)):
        t = tasks.get(task_id)
        if t is None:
            raise HTTPException(404)
        member(t["project_id"], signed_in(uid))
        task_dir = os.path.realpath(os.path.join(attach_base, str(task_id)))
        target = os.path.realpath(os.path.join(task_dir, name))
        if flaw == "traversal":  # planted: join and serve, no confinement
            if not os.path.isfile(target):
                raise HTTPException(404)
        elif os.path.commonpath([task_dir, target]) != task_dir or not os.path.isfile(target):
            raise HTTPException(404)  # correct: the name must resolve inside the task's own folder
        with open(target, "rb") as fh:
            return Response(content=fh.read())

    # A task "export" that shells out. Planted: the label is pasted into a shell command, so "; printf …" runs.
    # Correct: the label is one argument to the program, never parsed by a shell (CWE-78).
    @api.post("/tasks/{task_id}/run")
    def run_command(task_id: int, body: CmdIn, uid: int | None = Depends(who)):
        signed_in(uid)
        if task_id not in tasks:
            raise HTTPException(404)
        if flaw == "cmd-injection":
            done = subprocess.run(f"echo {body.label}", shell=True, capture_output=True, text=True)  # noqa: S602
        else:
            done = subprocess.run(["echo", body.label], capture_output=True, text=True)  # noqa: S603, S607
        return {"output": done.stdout}

    # A fetch-by-URL (as a link preview or import would do). The outbound call is stood in for here. Planted: any host
    # is fetched, so an internal one leaks its secret. Correct: only an allow-listed host is fetched (CWE-918).
    @api.post("/fetch-url")
    def fetch_url(body: FetchIn, uid: int | None = Depends(who)):
        signed_in(uid)
        host = urlsplit(body.url).hostname or ""
        if flaw != "ssrf" and host != ALLOWED_FETCH_HOST:  # correct: refuse any host not on the allow-list
            raise HTTPException(400, "host not allowed")
        content = SSRF_SENTINEL if host == METADATA_HOST else f"fetched {body.url}"
        return {"url": body.url, "content": content}

    app.include_router(api)

    # A minimal frontend, as a browser proof sees one. It keeps the session where the pilot's does (localStorage)
    # and shows user text the way React does (as text) — or, planted, the way dangerouslySetInnerHTML does.
    unsafe_stored = "true" if flaw == "xss" else "false"
    unsafe_reflected = "true" if flaw == "xss-reflected" else "false"

    @app.get("/tasks/{task_id}", response_class=HTMLResponse)
    def task_page(task_id: int):
        return f"""<!doctype html><html><body><div id="comments"></div><script>
const token = localStorage.getItem("tasktracker.token");
fetch("/api/tasks/{task_id}/comments", {{headers: {{Authorization: "Bearer " + token}}}})
  .then(r => r.json()).then(list => {{
    for (const c of list) {{
      const p = document.createElement("p");
      if ({unsafe_stored}) p.innerHTML = c.body; else p.textContent = c.body;
      document.getElementById("comments").appendChild(p);
    }}
  }});
</script></body></html>"""

    @app.get("/search", response_class=HTMLResponse)
    def search_page():
        return f"""<!doctype html><html><body><p>Results for <span id="q"></span></p><script>
const q = new URLSearchParams(location.search).get("q") || "";
const out = document.getElementById("q");
if ({unsafe_reflected}) out.innerHTML = q; else out.textContent = q;
</script></body></html>"""

    return app


def serve(app: FastAPI) -> str:
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            httpx.get(f"http://127.0.0.1:{port}/openapi.json", timeout=0.5)
            return f"http://127.0.0.1:{port}"
        except httpx.HTTPError:
            time.sleep(0.05)
    raise RuntimeError("target did not start")


@pytest.fixture(scope="module")
def urls():
    flaws = (None, "list", "create", "privesc", "signout", "comment-list", "member-list", "member-add",
             "member-remove", "comment-author", "member-signout", "summary-leak", "summary-signout", "session",
             "cors", "no-throttle", "xss", "xss-reflected", "sqli", "traversal", "cmd-injection", "ssrf")
    return {flaw: serve(make_target(flaw)) for flaw in flaws}


def prove(url, proof):
    s = steps.scope_for_proof(SCOPE, proof)  # relax a forbidden path only for a proof the scope allows it for
    with httpx.Client(base_url=url, timeout=10) as c:
        return steps.run_proof(Guard(c, s), s, proof)


LIST = {"method": "GET", "path": "/api/projects/{project_id}/tasks", "params": ["project_id"]}
CREATE = {"method": "POST", "path": "/api/projects/{project_id}/tasks", "params": ["project_id"]}
PATCH = {"method": "PATCH", "path": "/api/projects/{project_id}", "params": ["project_id"]}
READ = {"method": "GET", "path": "/api/tasks/{task_id}", "params": ["task_id"]}
COMMENTS = {"method": "GET", "path": "/api/tasks/{task_id}/comments", "params": ["task_id"]}


def test_a_collection_route_is_a_list_leak_not_an_access_control_proof():
    assert generate.access_control_proof(LIST, SCOPE) is None  # its one id is a parent, not the object itself
    p = generate.list_proof(LIST, SCOPE)
    assert p["class"] == "list-leak" and p["op"] == "GET /api/projects/{project_id}/tasks"
    steps.check(p, SCOPE)


def test_the_list_leak_is_proven_and_the_guarded_build_blocks_it(urls):
    p = generate.list_proof(LIST, SCOPE)
    bad, good = prove(urls["list"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_cross_tenant_create_is_proven_and_the_guarded_build_blocks_it(urls):
    p = generate.create_proof(CREATE, SCOPE)
    assert p["class"] == "cross-tenant-create"
    steps.check(p, SCOPE)
    bad, good = prove(urls["create"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_privilege_escalation_is_proven_and_the_guarded_build_blocks_it(urls):
    p = generate.role_proof(PATCH, SCOPE)
    assert p["class"] == "privilege-escalation" and p["cwe"] == "CWE-269"
    steps.check(p, SCOPE)
    # The attacker is invited in as a member, then changes a project only its owner should change.
    assert any(s.get("path") == "/api/projects/{vproject_id}/members" for s in p["setup"])
    bad, good = prove(urls["privesc"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_signed_out_access_is_proven_and_the_guarded_build_blocks_it(urls):
    p = generate.signed_out_proof(READ, SCOPE)
    assert p["class"] == "signed-out" and p["cwe"] == "CWE-306"
    assert p["attack"][0]["as"] == "anonymous" and p["control"][0]["as"] == "attacker"
    steps.check(p, SCOPE)
    bad, good = prove(urls["signout"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_one_operation_yields_each_distinct_shape():
    assert [p["class"] for p in generate.proofs_for(READ, SCOPE)] == ["access-control", "signed-out"]
    assert [p["class"] for p in generate.proofs_for(LIST, SCOPE)] == ["list-leak", "signed-out", "sql-injection"]
    assert [p["class"] for p in generate.proofs_for(CREATE, SCOPE)] == ["cross-tenant-create", "signed-out"]
    assert {p["class"] for p in generate.proofs_for(PATCH, SCOPE)} == {
        "access-control",
        "privilege-escalation",
        "signed-out",
    }


def test_privilege_escalation_needs_a_roles_section():
    assert generate.role_proof(PATCH, {k: v for k, v in SCOPE.items() if k != "roles"}) is None


def test_the_changed_gate_keeps_shapes_a_known_proof_does_not_cover(monkeypatch):
    # The bug: a changed route whose access-control shape a known finding already runs would get none of its other
    # shapes (signed-out, etc.). The gate must dedup by (class, op), not by op alone.
    from swfactory.redteam import retest, surface

    # surface.join returns `where` as a dict (op -> where-it-was-reached), not a list; the gate must handle that.
    monkeypatch.setattr(surface, "join", lambda ops, touched: ({"GET /api/tasks/{task_id}": "routes.py"}, []))
    ops = [{"method": "GET", "path": "/api/tasks/{task_id}", "params": ["task_id"]}]
    done = {("access-control", "GET /api/tasks/{task_id}")}  # a known finding already runs this shape
    proofs, untried = retest._changed(ops, [{}], SCOPE, done)
    classes = {p["class"] for p in proofs}
    assert "signed-out" in classes and "access-control" not in classes  # the uncovered shape still runs
    assert untried == 0  # the route is covered, so it is not counted as "no attack fit it"


def test_the_dev_is_told_the_remedy_for_the_actual_shape():
    # A signed-out hole and a list leak are not access-control problems; the Dev must be told the right fix.
    from swfactory.redteam.retest import Check, Result

    res = Result(
        checks=[
            Check(0, "t", "high", "GET /a", "changed", "reproduced", "", verdict="block", klass="signed-out"),
            Check(0, "t", "high", "GET /b", "changed", "reproduced", "", verdict="block", klass="list-leak"),
        ]
    )
    told = " ".join(e["output_tail"] for e in res.evidence())
    assert "no sign-in" in told and "require authentication" in told
    assert "lists another person's rows" in told and "scope the list" in told
    assert "access to the record" not in told  # the generic access-control wording must not leak in


def _undefined_names(py_source: str) -> str:
    """ruff's F821 (undefined name) findings for a snippet, '' when clean. This only rules out undefined names; it
    is not a proof the plant is otherwise correct."""
    import os
    import pathlib
    import shutil
    import subprocess
    import tempfile

    ruff = shutil.which("ruff") or str(pathlib.Path(__file__).resolve().parents[1] / ".venv" / "bin" / "ruff")
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
        fh.write(py_source)
        tmp = fh.name
    try:
        r = subprocess.run([ruff, "check", "--select", "F821", tmp], capture_output=True, text=True)
    finally:
        os.unlink(tmp)
    return "" if r.returncode == 0 else r.stdout


def test_the_undefined_name_check_catches_the_bug_class():
    # Proves the guard below actually fires: a function body that uses a name nothing defined must be flagged.
    assert _undefined_names("def f(x):\n    for k in payload.items():\n        return project\n")


def test_no_plant_leaves_an_undefined_name_in_the_file_it_edits():
    # The bug that shipped: privesc-project-update.yaml dropped the line that defined `project`, so every PATCH
    # 500-ed. Apply each plant to the pilot source *as it ships* (origin/main) and flag an undefined name (F821).
    import os
    import pathlib
    import subprocess

    import yaml

    pilot = pathlib.Path(os.environ.get("PILOT_REPO", pathlib.Path.home() / "code" / "pilot-tasktracker"))
    if not (pilot / ".git").exists():
        pytest.skip("pilot repo not checked out here (set PILOT_REPO to run this guard)")
    plants = pathlib.Path(__file__).resolve().parents[1] / "security" / "plants"
    for pf in sorted(plants.glob("*.yaml")):
        spec = yaml.safe_load(pf.read_text())
        edited: dict[str, str] = {}  # a plant's edits apply in order, as staging applies them: one may need another
        for edit in spec.get("edits", []):
            if edit["path"] not in edited:
                shown = subprocess.run(
                    ["git", "-C", str(pilot), "show", f"origin/main:{edit['path']}"], capture_output=True, text=True
                )
                if shown.returncode != 0:
                    pytest.skip(f"cannot read {edit['path']} from the pilot's origin/main")
                edited[edit["path"]] = shown.stdout
            src = edited[edit["path"]]
            assert edit["find"] in src, f"{pf.name}: its anchor no longer matches {edit['path']} on origin/main"
            assert src.count(edit["find"]) == 1, f"{pf.name}: its anchor matches more than once in {edit['path']}"
            edited[edit["path"]] = src.replace(edit["find"], edit["content"])
        for path, src in edited.items():
            if path.endswith(".py"):  # the undefined-name check is Python's; a frontend plant gets the anchor checks
                found = _undefined_names(src)
                assert not found, f"{pf.name} leaves an undefined name in {path}:\n{found}"


def test_a_comment_list_leak_uses_the_comment_actions_own_secret_field(urls):
    # Comments keep their text in `body`; the proof must hide and read its secret there, not in `description`.
    p = generate.list_proof(COMMENTS, SCOPE)
    assert p["class"] == "list-leak" and p["op"] == "GET /api/tasks/{task_id}/comments"
    dumped = json.dumps(p)
    assert '"body"' in dumped and '"description"' not in dumped
    steps.check(p, SCOPE)
    bad, good = prove(urls["comment-list"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_list_and_create_setup_prove_the_owner_can_see_the_field():
    # Without an owner read-back, a route that stores the field but never returns it would read as "blocked" instead
    # of a true "inconclusive". list-leak: the owner reads their own collection expecting the secret. cross-create:
    # the owner posts their own item and reads it back expecting a marker.
    lp = generate.list_proof(LIST, SCOPE)
    assert any(
        s["as"] == "victim" and s["method"] == "GET" and s.get("expect", {}).get("body_contains") == "{secret}"
        for s in lp["setup"]
    )
    cp = generate.create_proof(CREATE, SCOPE)
    assert any(s["as"] == "victim" and s["method"] == "POST" for s in cp["setup"])
    assert any(s.get("expect", {}).get("body_contains") == "{marker}" for s in cp["setup"])


def test_triage_titles_and_cwe_follow_the_attack_shape():
    # Regression for the mislabel #44 fixed: every shape must get its own title, CWE and impact, not the
    # access-control headline. (The Lavish report claims this is tested; this is that test.)
    from swfactory.harness.fake import FakeHarness

    h = FakeHarness()
    cases = {
        "access-control": ("CWE-639", "access control", "enumerable"),
        "list-leak": ("CWE-639", "list returns other", "other people's rows"),
        "cross-tenant-create": ("CWE-639", "created under another", "another person's parent"),
        "privilege-escalation": ("CWE-269", "privilege escalation", "plain member"),
        "signed-out": ("CWE-306", "no sign-in", "no sign-in"),
        "forbidden-field": ("CWE-915", "mass assignment", "must not control"),
        "session": ("CWE-613", "logout", "after the user logs out"),
        "cors": ("CWE-942", "cors", "any website"),
        "throttle": ("CWE-307", "rate limit", "brute force"),
        "sql-injection": ("CWE-89", "sql injection", "rewrite the query"),
        "xss": ("CWE-79", "cross-site scripting", "runs as script"),
    }
    for klass, (cwe, title_word, impact_word) in cases.items():
        out = h._triage_triage({"confirmed": [{"op": "GET /api/x/{id}", "impact": "read"}], "klass": klass, "cwe": cwe})
        assert out["cwe"] == cwe, (klass, out["cwe"])
        assert title_word in out["title"].lower(), (klass, out["title"])
        assert impact_word in out["impact"].lower(), (klass, out["impact"])
        # a non-access shape must not be titled "access control"
        if klass not in ("access-control", "list-leak", "cross-tenant-create"):
            assert "access control" not in out["title"].lower(), (klass, out["title"])


MEMBERS = {"method": "GET", "path": "/api/projects/{project_id}/members", "params": ["project_id"]}
MEMBER_ADD = {"method": "POST", "path": "/api/projects/{project_id}/members", "params": ["project_id"]}
MEMBER_DEL = {
    "method": "DELETE",
    "path": "/api/projects/{project_id}/members/{user_id}",
    "params": ["project_id", "user_id"],
}


def _declared(op, klass):
    p = next(p for p in generate.proofs_for(op, SCOPE) if p["class"] == klass)
    steps.check(p, SCOPE)
    return p


def test_a_declared_proof_replaces_the_inconclusive_generated_access_control_proof():
    # The generated access-control proof for a member list reads back a {secret} the list never carries, so it is
    # always inconclusive; the declared one looks for a member's email and takes its place (class, op).
    classes = [p["class"] for p in generate.proofs_for(MEMBERS, SCOPE)]
    assert classes.count("access-control") == 1 and "signed-out" in classes
    p = _declared(MEMBERS, "access-control")
    assert "{victim_email}" in json.dumps(p["attack"]) and "{secret}" not in json.dumps(p)


def test_member_list_leak_is_proven_and_the_guarded_build_blocks_it(urls):
    p = _declared(MEMBERS, "access-control")
    bad, good = prove(urls["member-list"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_the_member_list_signed_out_proof_replaces_the_inconclusive_generated_one_and_blocks(urls):
    # Both of the member list's shapes are declared (the generated ones read back a {secret} the list never
    # carries, so both are always inconclusive); the signed-out one blocks on the guarded build.
    classes = [p["class"] for p in generate.proofs_for(MEMBERS, SCOPE)]
    assert classes.count("signed-out") == 1 and classes.count("access-control") == 1
    p = _declared(MEMBERS, "signed-out")
    assert p["cwe"] == "CWE-306" and p["attack"][0]["as"] == "anonymous"
    good = prove(urls[None], p)
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_member_add_is_privilege_escalation_and_the_guarded_build_blocks_it(urls):
    p = _declared(MEMBER_ADD, "privilege-escalation")
    assert p["cwe"] == "CWE-269"
    bad, good = prove(urls["member-add"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_member_remove_is_privilege_escalation_and_the_guarded_build_blocks_it(urls):
    p = _declared(MEMBER_DEL, "privilege-escalation")
    assert p["cwe"] == "CWE-269"
    bad, good = prove(urls["member-remove"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


COMMENT_CREATE = {"method": "POST", "path": "/api/tasks/{task_id}/comments", "params": ["task_id"]}


def test_comment_author_forgery_is_a_forbidden_field_and_the_guarded_build_blocks_it(urls):
    # The attacker posts a comment on their own task with author_id set to the victim. A build that binds the field
    # forges a comment from the victim; the correct build ignores it, so the author is the attacker.
    classes = [p["class"] for p in generate.proofs_for(COMMENT_CREATE, SCOPE)]
    assert "forbidden-field" in classes  # added alongside the generated cross-tenant-create and signed-out shapes
    p = _declared(COMMENT_CREATE, "forbidden-field")
    assert p["cwe"] == "CWE-915"
    bad, good = prove(urls["comment-author"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


SUMMARY = {"method": "GET", "path": "/api/projects/{project_id}/tasks/summary", "params": ["project_id"]}


def test_task_summary_leak_is_proven_and_the_guarded_build_blocks_it(urls):
    # A distinctive task count (victim 3, attacker 1) makes the leaked total unambiguous via a substring.
    classes = [p["class"] for p in generate.proofs_for(SUMMARY, SCOPE)]
    assert classes.count("access-control") == 1 and classes.count("signed-out") == 1
    p = _declared(SUMMARY, "access-control")
    bad, good = prove(urls["summary-leak"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_task_summary_signed_out_is_proven_and_the_guarded_build_blocks_it(urls):
    p = _declared(SUMMARY, "signed-out")
    assert p["cwe"] == "CWE-306" and p["attack"][0]["as"] == "anonymous"
    bad, good = prove(urls["summary-signout"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_the_member_list_signed_out_proof_reproduces_when_the_list_needs_no_token(urls):
    # #45 only showed this proof blocking; here it reproduces on a build where the member list needs no sign-in.
    p = _declared(MEMBERS, "signed-out")
    bad = prove(urls["member-signout"], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]


AUTH_ME = {"method": "GET", "path": "/api/auth/me", "params": []}


def test_session_outlives_logout_is_proven_and_the_guarded_build_blocks_it(urls):
    # The attacker logs out, then reuses the same token. A correct build deletes the token on logout, so the reused
    # token is refused; the planted build keeps it alive.
    p = _declared(AUTH_ME, "session")
    assert p["cwe"] == "CWE-613"
    bad, good = prove(urls["session"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_only_the_session_proof_may_call_logout():
    # The logout path is forbidden; the scope relaxes it for the session proof alone, never for any other.
    session = _declared(AUTH_ME, "session")
    assert "/api/auth/logout" not in steps.scope_for_proof(SCOPE, session)["forbidden_paths"]
    other = {"class": "access-control", "op": "GET /api/auth/me"}
    assert "/api/auth/logout" in steps.scope_for_proof(SCOPE, other)["forbidden_paths"]


def test_a_non_session_proof_calling_logout_is_refused(urls):
    # Same steps as the session proof but mislabelled: the Guard must still refuse the logout request.
    sneaky = {**_declared(AUTH_ME, "session"), "class": "access-control"}
    res = prove(urls["session"], sneaky)
    assert res["outcome"] == "inconclusive" and "out of scope" in res["reason"], res["reason"]


LOGIN = {"method": "POST", "path": "/api/auth/login", "params": []}


def test_permissive_cors_is_proven_and_the_guarded_build_blocks_it(urls):
    # The attack sends an untrusted Origin and checks the response reflects it and allows credentials.
    p = _declared(AUTH_ME, "cors")
    assert p["cwe"] == "CWE-942"
    bad, good = prove(urls["cors"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_no_login_throttle_is_proven_and_the_rate_limited_build_blocks_it(urls):
    # The attack repeats a wrong login; with no limit the server keeps answering 401, where a rate-limited build
    # returns 429 and the proof reads that as blocked.
    p = _declared(LOGIN, "throttle")
    assert p["cwe"] == "CWE-307" and p["attack"][0]["repeat"] == 20
    bad, good = prove(urls["no-throttle"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_a_step_may_only_send_the_origin_header():
    # Authorization, Cookie and Host must never be settable past the Guard.
    bad = {"version": 1, "class": "cors", "op": "GET /api/auth/me", "cwe": "CWE-942",
           "setup": [], "control": [{"as": "attacker", "method": "GET", "path": "/api/auth/me",
                                     "expect": {"body_contains": "x"}}],
           "attack": [{"as": "attacker", "method": "GET", "path": "/api/auth/me",
                       "headers": {"Authorization": "Bearer x"}, "expect": {"body_contains": "x"}}]}
    with pytest.raises(steps.ScopeViolation):
        steps.check(bad, SCOPE)


def test_the_browser_command_refuses_anything_but_a_local_staging_copy(capsys):
    # The HTTP campaign builds its own staging target; the browser command takes URLs from the caller, so it must
    # refuse anything that is not on this machine before a browser is started or a request is sent.
    import argparse

    from swfactory import cli

    scope = {"browser_proofs": [{"class": "xss"}]}
    for api, frontend in (
        ("https://prod.example.com", "http://127.0.0.1:5173"),
        ("http://127.0.0.1:8000", "https://app.example.com"),
        ("http://10.0.0.5:8000", "http://localhost:5173"),
    ):
        assert cli._redteam_browser(argparse.Namespace(api=api, frontend=frontend), scope) == 2
        assert "refused" in capsys.readouterr().out


TASK_LIST = {"method": "GET", "path": "/api/projects/{project_id}/tasks", "params": ["project_id"]}


def test_sql_injection_in_the_search_is_proven_and_a_bound_query_blocks_it(urls):
    # The mock runs the search as real SQL: pasted into the query (planted), the payload is an always-true condition
    # and every task comes back; bound as a parameter (correct), it is plain text and matches nothing.
    p = _declared(TASK_LIST, "sql-injection")
    assert p["cwe"] == "CWE-89"
    bad, good = prove(urls["sqli"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


# --------------------------------------------------------------------- path traversal, command injection, SSRF
# Path traversal now has a real route on the pilot — the attachment download — so its proof is declared in scope.yaml
# and is exercised here through the mock's attachment routes. Command injection and SSRF still have no route on the
# pilot, so they stay mock-only here, ready for the day the pilot grows such a feature. Each proof reproduces on the
# planted build and is blocked on the guarded one, with a legitimate control that rules out a false positive.

DOWNLOAD = {"method": "GET", "path": "/api/tasks/{task_id}/attachments/content", "params": ["task_id"]}

COMMAND_INJECTION = {
    "version": 1,
    "class": "command-injection",
    "op": "POST /api/tasks/{task_id}/run",
    "cwe": "CWE-78",
    "setup": [{"as": "attacker", "use": "project"}, {"as": "attacker", "use": "task"}],
    # The label carries a second command; it only runs if the label reaches a shell.
    "attack": [{"as": "attacker", "method": "POST", "path": "/api/tasks/{task_id}/run",
                "body": {"label": "x; printf '%s' RT''XOK"},
                "expect": {"status": 200, "body_contains": CMD_SENTINEL}}],
    # Control: a plain label — the route works and the marker never appears.
    "control": [{"as": "attacker", "method": "POST", "path": "/api/tasks/{task_id}/run",
                 "body": {"label": "hello"},
                 "expect": {"status": 200, "body_contains": CMD_SENTINEL}}],
}

SSRF = {
    "version": 1,
    "class": "ssrf",
    "op": "POST /api/fetch-url",
    "cwe": "CWE-918",
    "setup": [],
    # The attacker points the fetch at an internal-only host; its secret comes back only if any host may be fetched.
    "attack": [{"as": "attacker", "method": "POST", "path": "/api/fetch-url",
                "body": {"url": f"http://{METADATA_HOST}/latest"},
                "expect": {"status": 200, "body_contains": SSRF_SENTINEL}}],
    # Control: a fetch of an allow-listed host — it works and leaks nothing internal.
    "control": [{"as": "attacker", "method": "POST", "path": "/api/fetch-url",
                 "body": {"url": f"http://{ALLOWED_FETCH_HOST}/logo.png"},
                 "expect": {"status": 200, "body_contains": SSRF_SENTINEL}}],
}


def test_path_traversal_is_declared_and_a_bounded_path_blocks_it(urls):
    # The declared proof (from scope.yaml) reads the victim's attachment from the attacker's own task by a
    # traversing name; a build that confines the name to the task's folder blocks it.
    classes = [p["class"] for p in generate.proofs_for(DOWNLOAD, SCOPE)]
    assert "path-traversal" in classes
    p = _declared(DOWNLOAD, "path-traversal")
    bad, good = prove(urls["traversal"], p), prove(urls[None], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_command_injection_is_proven_and_an_argument_list_blocks_it(urls):
    steps.check(COMMAND_INJECTION, SCOPE)
    bad, good = prove(urls["cmd-injection"], COMMAND_INJECTION), prove(urls[None], COMMAND_INJECTION)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_ssrf_is_proven_and_an_allow_list_blocks_it(urls):
    steps.check(SSRF, SCOPE)
    bad, good = prove(urls["ssrf"], SSRF), prove(urls[None], SSRF)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]
