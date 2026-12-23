"""Security Lab: the attack shapes beyond reading one record by id — a collection that leaks another user's rows,
creating under another user's parent, privilege escalation inside a shared project, and the same reached signed out.

Each is proven against a target where that one flaw is planted and one where it is enforced; the control (the
attacker doing the legitimate version to their own data) keeps every shape from being a false positive. The target
is like the pilot: accounts, projects with owner/member roles, tasks that live in a project and are reached by id.
"""

import threading
import time
from typing import Annotated

import httpx
import pytest
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from swfactory.redteam import generate, steps
from swfactory.redteam.probes import Guard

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


def make_target(flaw: str | None) -> FastAPI:
    """`flaw` plants exactly one weakness: 'list' (a project's task list skips membership), 'create' (creating a task
    skips membership), 'privesc' (changing a project needs only membership, not ownership), 'signout' (a task can be
    read with no token at all). None is the correct build, which guards every route."""
    app = FastAPI()
    api = APIRouter(prefix="/api")
    bearer = HTTPBearer(auto_error=False)
    users: dict[int, str] = {}
    tokens: dict[str, int] = {}
    projects: dict[int, dict] = {}  # id -> {id, owner, description, members: {uid: role}}
    tasks: dict[int, dict] = {}

    class Reg(BaseModel):
        email: str
        name: str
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
        tok = f"tok-{uid}"
        tokens[tok] = uid
        return {"access_token": tok, "user": {"id": uid}}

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

    @api.post("/projects/{project_id}/members", status_code=201)
    def add_member(project_id: int, body: Member, uid: int | None = Depends(who)):
        p = member(project_id, signed_in(uid))
        if p["members"].get(uid) != "owner":
            raise HTTPException(403)
        invitee = next((u for u, e in users.items() if e == body.email), None)
        if invitee is None:
            raise HTTPException(404)
        p["members"].setdefault(invitee, "member")
        return {"user": {"id": invitee}, "role": p["members"][invitee]}

    @api.get("/projects/{project_id}/tasks")
    def list_tasks(project_id: int, uid: int | None = Depends(who)):
        if flaw != "list":  # planted: the membership check is gone
            member(project_id, signed_in(uid))
        return [t for t in tasks.values() if t["project_id"] == project_id]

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

    app.include_router(api)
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
    return {flaw: serve(make_target(flaw)) for flaw in (None, "list", "create", "privesc", "signout")}


def prove(url, proof):
    with httpx.Client(base_url=url, timeout=10) as c:
        return steps.run_proof(Guard(c, SCOPE), SCOPE, proof)


LIST = {"method": "GET", "path": "/api/projects/{project_id}/tasks", "params": ["project_id"]}
CREATE = {"method": "POST", "path": "/api/projects/{project_id}/tasks", "params": ["project_id"]}
PATCH = {"method": "PATCH", "path": "/api/projects/{project_id}", "params": ["project_id"]}
READ = {"method": "GET", "path": "/api/tasks/{task_id}", "params": ["task_id"]}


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
    assert [p["class"] for p in generate.proofs_for(LIST, SCOPE)] == ["list-leak", "signed-out"]
    assert [p["class"] for p in generate.proofs_for(CREATE, SCOPE)] == ["cross-tenant-create", "signed-out"]
    assert {p["class"] for p in generate.proofs_for(PATCH, SCOPE)} == {
        "access-control",
        "privilege-escalation",
        "signed-out",
    }


def test_privilege_escalation_needs_a_roles_section():
    assert generate.role_proof(PATCH, {k: v for k, v in SCOPE.items() if k != "roles"}) is None
