"""Security Lab: the access-control proof for DELETE. A deleted object cannot be read back, so the proof watches the
owner's collection and checks the secret vanished. Proven against a target where the delete guard is planted off and
one where it is enforced; the owner's own object and a non-existent id keep it from being a false positive."""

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
    "max_requests": 300,
    "max_rps": 10000,
    "signup": {
        "path": "/api/auth/register",
        "token": "access_token",
        "body": {"email": "{who}-{run}@example.com", "name": "{who}", "password": "pw-{run}"},
    },
    "secret_field": "description",
    "actions": {
        "project": {"method": "POST", "path": "/api/projects", "body": {"name": "P"}, "save": {"project_id": "id"}},
        "task": {
            "method": "POST",
            "path": "/api/projects/{project_id}/tasks",
            "body": {"title": "T"},
            "save": {"task_id": "id"},
        },
    },
}
DELETE_OP = {"method": "DELETE", "path": "/api/tasks/{task_id}", "params": ["task_id"]}


def make_target(planted: bool) -> FastAPI:
    """Like the pilot: tasks live in a project and are reached by id. Listing a project's tasks is owner-only, so the
    owner can always watch their own collection. Deleting checks membership unless `planted`."""
    app = FastAPI()
    api = APIRouter(prefix="/api")
    bearer = HTTPBearer()
    users, projects, tasks, tokens = {}, {}, {}, {}

    class Reg(BaseModel):
        email: str
        name: str
        password: str

    class Proj(BaseModel):
        name: str
        description: str = ""

    class TaskIn(BaseModel):
        title: str
        description: str = ""

    def me(cred: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> int:
        if cred.credentials not in tokens:
            raise HTTPException(401)
        return tokens[cred.credentials]

    @api.post("/auth/register", status_code=201)
    def register(r: Reg):
        uid = len(users) + 1
        users[uid] = r.email
        tok = f"tok-{uid}-{r.email}"
        tokens[tok] = uid
        return {"access_token": tok, "user": {"id": uid}}

    @api.post("/projects", status_code=201)
    def create_project(p: Proj, uid: int = Depends(me)):
        pid = len(projects) + 1
        projects[pid] = {"id": pid, "owner": uid, **p.model_dump()}
        return projects[pid]

    @api.post("/projects/{project_id}/tasks", status_code=201)
    def create_task(project_id: int, t: TaskIn, uid: int = Depends(me)):
        if projects.get(project_id, {}).get("owner") != uid:
            raise HTTPException(404)
        tid = len(tasks) + 1
        tasks[tid] = {"id": tid, "project_id": project_id, **t.model_dump()}
        return tasks[tid]

    @api.get("/projects/{project_id}/tasks")
    def list_tasks(project_id: int, uid: int = Depends(me)):
        if projects.get(project_id, {}).get("owner") != uid:
            raise HTTPException(404)
        return [t for t in tasks.values() if t["project_id"] == project_id]

    @api.delete("/tasks/{task_id}", status_code=204)
    def delete_task(task_id: int, uid: int = Depends(me)):
        t = tasks.get(task_id)
        if t is None:
            raise HTTPException(404)
        if not planted and projects[t["project_id"]]["owner"] != uid:
            raise HTTPException(403)
        tasks.pop(task_id)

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
    return {"planted": serve(make_target(True)), "clean": serve(make_target(False))}


def prove(url, proof):
    with httpx.Client(base_url=url, timeout=10) as c:
        return steps.run_proof(Guard(c, SCOPE), SCOPE, proof)


@pytest.fixture
def proof():
    p = generate.access_control_proof(DELETE_OP, SCOPE)
    assert p is not None
    return p


def test_a_delete_op_becomes_an_access_control_proof(proof):
    assert proof["op"] == "DELETE /api/tasks/{task_id}" and proof["cwe"] == "CWE-639"
    steps.check(proof, SCOPE)  # a malformed or out-of-scope proof raises here


def test_the_attacker_object_is_made_first_so_the_owner_collection_is_watched(proof):
    # Attacker's objects are seeded before the victim's, so the collection path's parent id in context is the
    # victim's at observation time; the owner confirms the secret is listed while the task still exists.
    assert [(s["as"], s.get("use") or s["method"]) for s in proof["setup"]] == [
        ("attacker", "project"),
        ("attacker", "task"),
        ("victim", "project"),
        ("victim", "task"),
        ("victim", "GET"),
    ]
    assert proof["setup"][-1]["expect"] == {"body_contains": "{secret}"}
    assert proof["attack"][-1] == {
        "as": "victim",
        "method": "GET",
        "path": "/api/projects/{project_id}/tasks",
        "expect": {"body_excludes": "{secret}"},
    }
    assert proof["attack"][0]["method"] == "DELETE" and proof["control"][0]["method"] == "DELETE"


def test_the_planted_delete_is_proven_and_the_guarded_build_blocks_it(urls, proof):
    bad, good = prove(urls["planted"], proof), prove(urls["clean"], proof)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_delete_stays_out_of_a_scope_that_does_not_allow_it():
    no_delete = {**SCOPE, "allowed_methods": ["GET", "POST", "PATCH"]}
    assert generate.access_control_proof(DELETE_OP, no_delete) is None
