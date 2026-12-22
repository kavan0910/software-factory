"""Security Lab phase 1, end to end through the campaign: the three red-team bugs this phase fixes.

1. A write-only flaw (the attacker can change but not read) is proven and filed; it used to be lost.
2. A retest that cannot run is inconclusive and leaves the finding open; it used to be marked fixed.
3. Flaws on different routes are separate findings; every confirmed probe used to collapse into one.
And a real finding (no planted build to compare with) gets a control: its proof's own legitimate request.
"""

from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from test_phase7 import campaign, serve

from swfactory.redteam import campaign as rt


def target(*, read_task=False, write_task=False, read_project=False) -> FastAPI:
    """A pilot-like API where each flag opens one route to anyone signed in."""
    app, api, bearer = FastAPI(), APIRouter(prefix="/api"), HTTPBearer()
    tokens, projects, tasks = {}, {}, {}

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

    class Patch(BaseModel):
        description: str | None = None

    def me(cred: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> int:
        if cred.credentials not in tokens:
            raise HTTPException(401)
        return tokens[cred.credentials]

    @api.post("/auth/register", status_code=201)
    def register(r: Reg):
        tok = f"tok-{len(tokens) + 1}"
        tokens[tok] = len(tokens) + 1
        return {"access_token": tok}

    @api.post("/projects", status_code=201)
    def make_project(p: Proj, uid: int = Depends(me)):
        pid = len(projects) + 1
        projects[pid] = {"id": pid, "owner": uid, **p.model_dump()}
        return projects[pid]

    @api.get("/projects/{project_id}")
    def get_project(project_id: int, uid: int = Depends(me)):
        p = projects.get(project_id)
        if not p or (not read_project and p["owner"] != uid):
            raise HTTPException(404)
        return p

    @api.post("/projects/{project_id}/tasks", status_code=201)
    def make_task(project_id: int, t: TaskIn, uid: int = Depends(me)):
        if projects.get(project_id, {}).get("owner") != uid:
            raise HTTPException(404)
        tid = len(tasks) + 1
        tasks[tid] = {"id": tid, "project_id": project_id, **t.model_dump()}
        return tasks[tid]

    def task(tid: int, uid: int, open_: bool):
        t = tasks.get(tid)
        if t is None or (not open_ and projects[t["project_id"]]["owner"] != uid):
            raise HTTPException(404)
        return t

    @api.get("/tasks/{task_id}")
    def get_task(task_id: int, uid: int = Depends(me)):
        return task(task_id, uid, read_task)

    @api.patch("/tasks/{task_id}")
    def patch_task(task_id: int, body: Patch, uid: int = Depends(me)):
        t = task(task_id, uid, write_task)
        if body.description is not None:
            t["description"] = body.description
        return t

    app.include_router(api)
    return app


@pytest.fixture(scope="module")
def urls():
    return {
        "write_only": serve(target(write_task=True)),
        "two_routes": serve(target(read_task=True, read_project=True)),
        "both": serve(target(read_task=True, write_task=True)),
    }


def test_a_write_only_flaw_is_proven_and_filed(line, urls):
    res = campaign(line, rt.LocalStaging(urls["write_only"]), plants=())
    [f] = res["findings"]
    assert f["ops"] == ["PATCH /api/tasks/{task_id}"] and f["verified"] and f["ticket"]
    assert line.tracker.get_issue(f["ticket"]).issue_type == "Bug"


def test_flaws_on_different_routes_are_separate_findings(line, urls):
    res = campaign(line, rt.LocalStaging(urls["two_routes"]), plants=(), file=False)
    assert sorted(f["route"] for f in res["findings"]) == ["/api/projects/{project_id}", "/api/tasks/{task_id}"]


def test_a_real_finding_gets_a_control_on_its_own_build(line, urls):
    [f] = campaign(line, rt.LocalStaging(urls["both"]), plants=(), file=False)["findings"]
    assert f["control_clean"] is True  # the proof's legitimate request worked and did not show the effect


def test_a_retest_that_cannot_run_is_inconclusive_and_never_fixed(line, urls):
    [f] = campaign(line, rt.LocalStaging(urls["both"]), plants=())["findings"]
    dead = rt.verify_fixed(line.f, line.con, rt.LocalStaging("http://127.0.0.1:9"), f["id"])
    assert dead["outcome"] == "inconclusive" and dead["status"] == "open"
    row = line.con.execute("SELECT status, fixed_at FROM redteam_findings WHERE id = ?", (f["id"],)).fetchone()
    assert row["status"] == "open" and row["fixed_at"] is None


def test_a_scope_for_another_repo_is_refused(line):
    with pytest.raises(ValueError, match="no scope for"):
        rt.load_scope(line.f, "billing-service")
