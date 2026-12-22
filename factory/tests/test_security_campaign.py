"""Security Lab phase 1, end to end through the campaign: the three red-team bugs this phase fixes.

1. A write-only flaw (the attacker can change but not read) is proven and filed; it used to be lost.
2. A retest that cannot run is inconclusive and leaves the finding open; it used to be marked fixed.
3. Flaws on different routes are separate findings; every confirmed probe used to collapse into one.
And a real finding (no planted build to compare with) gets a control: its proof's own legitimate request.
"""

import json
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from test_phase7 import campaign, serve

from swfactory.redteam import campaign as rt


def target(*, read_task=False, write_task=False, read_project=False, hide_field=False, ignore_writes=False) -> FastAPI:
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
        t = task(task_id, uid, read_task)
        return {k: v for k, v in t.items() if k != "description"} if hide_field else t

    @api.patch("/tasks/{task_id}")
    def patch_task(task_id: int, body: Patch, uid: int = Depends(me)):
        t = task(task_id, uid, write_task)
        if body.description is not None and not ignore_writes:
            t["description"] = body.description
        return {k: v for k, v in t.items() if k != "description"} if hide_field else t

    app.include_router(api)
    return app


@pytest.fixture(autouse=True)
def no_rate_limit(factory_root):
    """The targets are servers in this process; the limiter itself is tested in test_phase7."""
    p = factory_root / "security/scope.yaml"
    p.write_text(p.read_text().replace("max_rps: 20", "max_rps: 10000"))


@pytest.fixture(scope="module")
def urls():
    return {
        "write_only": serve(target(write_task=True)),
        "two_routes": serve(target(read_task=True, read_project=True)),
        "both": serve(target(read_task=True, write_task=True)),
        "read_only": serve(target(read_task=True)),
        # wide open, but the answer never carries the field a proof watches
        "hidden": serve(target(read_task=True, write_task=True, hide_field=True)),
        # answers 200 to anyone's change and quietly drops it
        "ignored": serve(target(write_task=True, ignore_writes=True)),
    }


def whys(con, campaign=None) -> dict:
    rows = con.execute("SELECT detail FROM events WHERE kind = 'redteam_op_inconclusive'")
    return {json.loads(r[0])["op"]: json.loads(r[0])["why"] for r in rows}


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


@pytest.mark.parametrize(
    ("which", "unwatchable"),
    [
        ("hidden", ["GET /api/tasks/{task_id}", "PATCH /api/tasks/{task_id}"]),
        ("ignored", ["PATCH /api/tasks/{task_id}"]),
    ],
    ids=["answer-omits-the-field", "change-is-ignored"],
)
def test_an_open_route_the_proof_cannot_watch_is_inconclusive_never_blocked(line, urls, which, unwatchable):
    """The task route is wide open, but nothing the proof can see changes. That is not evidence of a working guard,
    so it must not read as blocked: the owner's own attempt fails first, and the proof says it learned nothing."""
    res = campaign(line, rt.LocalStaging(urls[which]), plants=(), file=False)
    assert res["findings"] == []  # wide open, but nothing was proven: silence here is honest, "blocked" would not be
    why = whys(line.con)
    assert sorted(op for op in why if op in unwatchable) == sorted(unwatchable)
    assert all("setup step" in why[op] for op in unwatchable)


def test_a_retest_cannot_call_a_flaw_fixed_once_the_field_disappears(line, urls):
    """A real regression trap: the flaw is open, someone renames the field, and the old proof can no longer watch it.
    The finding stays open."""
    [f] = campaign(line, rt.LocalStaging(urls["both"]), plants=())["findings"]
    out = rt.verify_fixed(line.f, line.con, rt.LocalStaging(urls["hidden"]), f["id"])
    assert out["outcome"] == "inconclusive" and out["status"] == "open"


def test_a_second_campaign_adds_its_new_operation_to_the_open_finding(line, urls):
    """The route's read flaw is found first, its write flaw later. The later proof is merged into the open finding,
    so a retest re-runs both; it used to sit in a duplicate row that verify never read."""
    [first] = campaign(line, rt.LocalStaging(urls["read_only"]), plants=(), file=False, campaign="rt-a")["findings"]
    assert first["ops"] == ["GET /api/tasks/{task_id}"]
    [second] = campaign(line, rt.LocalStaging(urls["both"]), plants=(), file=False, campaign="rt-b")["findings"]
    assert second["duplicate_of"] == first["id"]
    row = line.con.execute("SELECT ops_json, proofs_json FROM redteam_findings WHERE id = ?", (first["id"],)).fetchone()
    assert json.loads(row["ops_json"])["ops"] == ["GET /api/tasks/{task_id}", "PATCH /api/tasks/{task_id}"]
    assert {p["op"] for p in json.loads(row["proofs_json"])} == set(json.loads(row["ops_json"])["ops"])
    re_run = rt.verify_fixed(line.f, line.con, rt.LocalStaging(urls["both"]), first["id"])
    assert [r["op"] for r in re_run["results"]] == json.loads(row["ops_json"])["ops"]  # the retest covers both


def test_a_retest_still_runs_after_the_run_folder_is_pruned(line, urls):
    """Runs are pruned after 90 days. The proofs live in the database, so a retest falls back to the repo's scope as
    it stands today rather than failing because a file is gone."""
    import shutil

    [f] = campaign(line, rt.LocalStaging(urls["both"]), plants=(), file=False)["findings"]
    shutil.rmtree(line.con.execute("SELECT chain_dir FROM redteam_findings WHERE id = ?", (f["id"],)).fetchone()[0])
    out = rt.verify_fixed(line.f, line.con, rt.LocalStaging(urls["both"]), f["id"])
    assert out["outcome"] == "reproduced" and out["status"] == "open"
