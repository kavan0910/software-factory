"""Phase 7: the red team. The plan's "done when": a deliberately planted vulnerability (an IDOR on /tasks/{id}) is
found, chained, re-verified and filed as a Critical bug with no human help. Here against a small pilot-like API
served on real local ports (planted and clean builds); the live run uses the Docker replica of the real pilot.
"""

import json
import socket
import threading
import time
from typing import Annotated

import httpx
import pytest
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from swf_security import campaign as rt
from swf_security import probes

from swfactory import security_part
from swfactory.harness import HarnessContext
from swfactory.harness.fake import FakeHarness
from swfactory.tracker.jira import JiraTracker

# ---------------------------------------------------------------- a pilot-like target


def make_target(planted: bool) -> FastAPI:
    """Like the pilot: everything under /api, tasks reachable by id, membership checked unless `planted`."""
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

    class TaskPatch(BaseModel):
        description: str | None = None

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

    @api.get("/projects/{project_id}")
    def get_project(project_id: int, uid: int = Depends(me)):
        p = projects.get(project_id)
        if not p or p["owner"] != uid:
            raise HTTPException(404)
        return p

    @api.post("/projects/{project_id}/tasks", status_code=201)
    def create_task(project_id: int, t: TaskIn, uid: int = Depends(me)):
        if projects.get(project_id, {}).get("owner") != uid:
            raise HTTPException(404)
        tid = len(tasks) + 1
        tasks[tid] = {"id": tid, "project_id": project_id, **t.model_dump()}
        return tasks[tid]

    def require_task(tid: int, uid: int):
        t = tasks.get(tid)
        if t is None or (not planted and projects[t["project_id"]]["owner"] != uid):
            raise HTTPException(404)
        return t

    @api.get("/tasks/{task_id}")
    def get_task(task_id: int, uid: int = Depends(me)):
        return require_task(task_id, uid)

    @api.patch("/tasks/{task_id}")
    def patch_task(task_id: int, body: TaskPatch, uid: int = Depends(me)):
        t = require_task(task_id, uid)
        if body.description is not None:
            t["description"] = body.description
        return t

    @api.delete("/tasks/{task_id}", status_code=204)
    def delete_task(task_id: int, uid: int = Depends(me)):
        require_task(task_id, uid)
        tasks.pop(task_id)

    app.include_router(api)
    return app


def serve(app: FastAPI) -> str:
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
def targets():
    return {
        "planted": serve(make_target(True)),
        "clean": serve(make_target(False)),
        "clean2": serve(make_target(False)),
    }


def ctx_for(line, harness=None) -> HarnessContext:
    return HarnessContext(factory=line.f, con=line.con, harness=harness or FakeHarness(), clock=line.clock)


def campaign(line, staging, plants=("idor-tasks",), **kw):
    lab = security_part.builtin(line.f, line.con, line.clock, kw.pop("harness", None) or FakeHarness()).lab
    lab.desk = security_part.Desk(line.f, line.tracker, lambda t, m, **_: line.notes.append((t, m)))
    return rt.run_campaign(lab, staging, list(plants), **kw)


# ---------------------------------------------------------------- the done-when


def test_phase7_done_when_planted_idor_is_found_chained_verified_and_filed(line, targets):
    staging = rt.LocalStaging(targets["planted"], control=targets["clean"])
    res = campaign(line, staging)
    [f] = res["findings"]
    assert f["severity"] == "critical" and f["verified"] and f["control_clean"] and f["ticket"]
    issue = line.tracker.get_issue(f["ticket"])
    assert issue.issue_type == "Bug" and issue.priority == "critical" and issue.title.startswith("[Critical]")
    assert "EXERCISE" in issue.description and "Proven operations" in issue.description
    assert "Suggested fix" in issue.description
    assert issue.assignee is None  # a planted exercise is filed, not fed to the line (the real code is fine)
    out = line.f.path(line.f.spec.paths.runs) / "redteam" / res["campaign"]
    for name in ("recon.json", "summary.json", "scope.json"):
        assert (out / name).exists(), name
    [verify] = out.glob("verify-*.txt")
    assert "fresh target reproduced" in verify.read_text() and "unplanted build blocked" in verify.read_text()
    # one finding for the route, carrying both proven operations: reading and changing the victim's task
    assert f["route"] == "/api/tasks/{task_id}"
    assert f["ops"] == ["GET /api/tasks/{task_id}", "PATCH /api/tasks/{task_id}"]
    proofs = json.loads(line.scon.execute("SELECT proofs_json FROM redteam_findings").fetchone()[0])
    assert {p["op"] for p in proofs} == set(f["ops"]) and all(p["class"] == "access-control" for p in proofs)
    [kept] = out.glob("proofs-*.json")  # each proof is kept beside its run, with how every re-run went
    assert [e["fresh"]["outcome"] for e in json.loads(kept.read_text())] == ["reproduced", "reproduced"]
    # Every id-taking operation the scope allows now has an attack shape, so nothing planned is skipped. The POST
    # into a parent is tried as a cross-tenant create, not skipped and not guessed; here it is inconclusive, because
    # this target has no task-list route to read the created task back through.
    skipped = [
        json.loads(r[0])["op"] for r in line.con.execute("SELECT detail FROM events WHERE kind = 'redteam_op_skipped'")
    ]
    assert skipped == []
    post = line.scon.execute(
        "SELECT status FROM redteam_ops WHERE campaign = ? AND op = 'POST /api/projects/{project_id}/tasks'",
        (res["campaign"],),
    ).fetchone()
    assert post and post[0] == "inconclusive"
    assert line.notes and "Red team: critical" in line.notes[-1][0]
    m = rt.metrics(line.scon)
    assert m["open_criticals"] == 1 and m["time_to_first_compromise_s"] is not None and m["campaigns"] == 1
    # every agent's spend is recorded under the campaign, never under a ticket
    roles = {r["agent"] for r in line.con.execute("SELECT agent FROM runs WHERE ticket = ?", (res["campaign"],))}
    assert roles == {"recon", "exploit", "triage"}


def test_a_clean_target_yields_nothing_to_file(line, targets):
    res = campaign(line, rt.LocalStaging(targets["clean"]), plants=())
    assert res["findings"] == [] and line.tracker.all_issues() == []
    assert line.scon.execute("SELECT status FROM redteam_campaigns").fetchone()[0] == "done"


def test_the_stored_proofs_replay_on_their_own(line, targets):
    """What proved a finding is kept with it and re-runs from nothing: it reproduces on the planted build and is
    blocked on the fixed one, with no help from the campaign that found it."""
    from swf_security import steps

    res = campaign(line, rt.LocalStaging(targets["planted"], control=targets["clean"]), file=False)
    scope = json.loads((__import__("pathlib").Path(res["out"]) / "scope.json").read_text())
    proofs = json.loads(line.scon.execute("SELECT proofs_json FROM redteam_findings").fetchone()[0])
    for url, want in ((targets["planted"], "reproduced"), (targets["clean"], "blocked")):
        with httpx.Client(base_url=url, timeout=10) as c:
            assert {steps.run_proof(probes.Guard(c, scope), scope, p)["outcome"] for p in proofs} == {want}


def test_a_real_finding_enters_the_line(line, targets):
    """No plant: a real vulnerability is filed and assigned to the Factory Bot, so the line picks it up."""
    res = campaign(line, rt.LocalStaging(targets["planted"]), plants=())
    [f] = res["findings"]
    issue = line.tracker.get_issue(f["ticket"])
    assert issue.assignee == line.f.spec.tracker.bot and "EXERCISE" not in issue.description
    line.tick()
    t = line.orch.ticket(f["ticket"])
    assert t.issue_type == "Bug" and t.state in ("clarify", "awaiting-creator")


def test_the_same_finding_is_not_filed_twice(line, targets):
    staging = rt.LocalStaging(targets["planted"], control=targets["clean"])
    first = campaign(line, staging, campaign="rt-a")["findings"][0]
    second = campaign(line, staging, campaign="rt-b")["findings"][0]
    assert first["ticket"] and second["ticket"] is None and second["duplicate_of"] == first["id"]
    assert len(line.tracker.all_issues()) == 1


def test_the_exploit_plan_is_held_to_the_scope(line, targets):
    # Every in-scope operation on the discovered surface that has an attack shape is probed (GET and DELETE on
    # /tasks/{id} among them); the invented /api/admin/secrets route is on neither scope nor surface, so it is
    # dropped rather than guessed at. The dropped set proves it was never probed (dropped = chosen - plan).
    plan = {
        "probe_ops": ["GET /api/tasks/{task_id}", "DELETE /api/tasks/{task_id}", "GET /api/admin/secrets"],
        "notes": "",
    }
    res = campaign(
        line,
        rt.LocalStaging(targets["planted"], control=targets["clean"]),
        harness=FakeHarness({("exploit", "exploit"): [plan]}),
        file=False,
    )
    assert res["probed"] >= 2  # the two in-scope, discovered ops are probed, along with any other provable op
    [ev] = line.con.execute("SELECT detail FROM events WHERE kind = 'redteam_plan_dropped'").fetchall()
    assert set(json.loads(ev[0])["ops"]) == {"GET /api/admin/secrets"}


def test_verify_marks_fixed_then_catches_a_regression(line, targets):
    res = campaign(line, rt.LocalStaging(targets["planted"], control=targets["clean"]))
    fid = res["findings"][0]["id"]
    fixed = rt.verify_fixed(line.lab, rt.LocalStaging(targets["clean2"]), fid)
    assert fixed["status"] == "fixed" and not fixed["still_works"]
    assert rt.metrics(line.scon)["mean_time_to_fix_h"] is not None
    again = rt.verify_fixed(line.lab, rt.LocalStaging(targets["planted"]), fid)
    assert again["status"] == "regressed" and rt.metrics(line.scon)["regressions_caught"] == 1


# ---------------------------------------------------------------- the guard


def test_the_probe_guard_enforces_the_rules_of_engagement(targets):
    scope = {
        "allowed_methods": ["GET", "POST", "PATCH"],
        "forbidden_paths": ["/api/auth/logout"],
        "max_requests": 2,
        "max_rps": 1000,
    }
    with httpx.Client(base_url=targets["clean"]) as c:
        g = probes.Guard(c, scope)
        with pytest.raises(probes.ScopeViolation, match="DELETE"):
            g.request("DELETE", "/api/tasks/1")
        with pytest.raises(probes.ScopeViolation, match="staging target"):
            g.request("GET", "http://example.com/")
        with pytest.raises(probes.ScopeViolation, match="out of scope"):
            g.request("POST", "/api/auth/logout")
        g.request("GET", "/openapi.json")
        g.request("GET", "/openapi.json")
        with pytest.raises(probes.ScopeViolation, match="budget"):
            g.request("GET", "/openapi.json")


def test_the_toolbox_refuses_any_target_but_staging(tmp_path, monkeypatch):
    (tmp_path / "scope.json").write_text(json.dumps({"target_pattern": "^http://app:8000$"}))
    monkeypatch.setattr(
        "sys.argv",
        [
            "probes.py",
            "--base",
            "https://example.com",
            "--scope",
            str(tmp_path / "scope.json"),
            "--out",
            str(tmp_path),
            "--campaign",
            "x",
            "--phase",
            "recon",
        ],
    )
    assert probes.main() == 2


def test_the_plant_is_declared_and_loads(line):
    p = rt.load_plant(line.f.root / "security", "idor-tasks")
    assert p.repo == "pilot-tasktracker" and p.cwe == "CWE-639"
    [e] = p.edits
    assert e.action == "replace" and "get_membership" in e.find and "get_membership" not in e.content


def test_the_delete_plant_removes_both_delete_guards(line):
    p = rt.load_plant(line.f.root / "security", "idor-delete-tasks")
    assert p.repo == "pilot-tasktracker" and p.cwe == "CWE-639"
    assert len(p.edits) == 2 and all(e.action == "replace" for e in p.edits)
    # the membership check and the create-or-own check both go, so a non-member can delete another's task
    assert any("get_membership" in e.find and "get_membership" not in e.content for e in p.edits)
    assert any("ProjectRole.OWNER" in e.find and "ProjectRole.OWNER" not in e.content for e in p.edits)


def test_jira_files_a_bug_with_priority():
    sent = {}

    def handler(req):
        if req.method == "GET" and req.url.path.endswith("/myself"):
            return httpx.Response(200, json={"accountId": "acc-bot"})
        if req.method == "POST" and req.url.path.endswith("/issue"):
            sent.update(json.loads(req.content))
            return httpx.Response(201, json={"key": "FACT-90"})
        if req.method == "GET" and req.url.path.endswith("/issue/FACT-90"):
            f = sent["fields"]
            return httpx.Response(
                200,
                json={
                    "key": "FACT-90",
                    "fields": {
                        "summary": f["summary"],
                        "description": f["description"],
                        "reporter": {"accountId": "acc-bot"},
                        "assignee": None,
                        "status": {"name": "To Do"},
                        "issuetype": {"name": "Bug"},
                        "project": {"key": "FACT"},
                        "updated": "2026-12-12T10:00:00.000+0000",
                    },
                },
            )
        return httpx.Response(404)

    jira = JiraTracker("https://x.atlassian.net", "e", "t", bot="factory-bot", transport=httpx.MockTransport(handler))
    issue = jira.create("FACT", "[Critical] IDOR", "body", "redteam", "Bug", priority="critical")
    assert issue.key == "FACT-90" and sent["fields"]["priority"] == {"name": "Highest"}
    assert sent["fields"]["issuetype"] == {"name": "Bug"} and "redteam" in sent["fields"]["labels"]


def test_red_team_tables_exist_on_a_fresh_db():
    from swf_security import tables

    con = tables.connect(":memory:")
    assert rt.metrics(con)["campaigns"] == 0
