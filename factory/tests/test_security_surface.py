"""Security Lab: what there is to attack, what became of it, attacks on similar routes, and the running-app scanners."""

import json
import subprocess
import threading
import time

import pytest
from test_build import SUB, dev
from test_phase7 import campaign, serve
from test_security_campaign import target
from test_security_loop import checks, drive, finding, no_rate_limit, stage, urls  # noqa: F401 - fixtures

from swfactory import db, source_review
from swfactory.harness import FakeHarness
from swfactory.redteam import campaign as rt
from swfactory.redteam import dast, surface

READ, WRITE = "GET /api/tasks/{task_id}", "PATCH /api/tasks/{task_id}"

APP = {
    "app/main.py": 'app.include_router(tasks.router, prefix="/api")\n',
    "app/tasks.py": 'router = APIRouter(prefix="/tasks", tags=["t"])\n@router.get("/{tid}")\ndef a(): ...\n'
    '@router.patch(\n    "/{tid}",\n)\ndef b(): ...\n@router.get("/export")\ndef c(): ...\n',
    "tests/test_tasks.py": '@app.get("/only-in-a-test")\ndef d(): ...\n',
    "web/api.ts": 'export const list = () => api.get("/browser-call");\n',
    "server/index.js": 'const express = require("express");\napp.use("/v2", router);\nrouter.get("/things/:id", h);\n',
}


@pytest.fixture
def tree(tmp_path):
    d = tmp_path / "src"
    for name, text in APP.items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text)
    subprocess.run("git init -q && git add -A", shell=True, cwd=d, check=True)
    return d


def ops(line, cid=None) -> dict:
    return {o["op"]: o for o in surface.coverage(line.con)["ops"]}


def test_routes_come_from_the_source_and_not_from_tests_or_browser_calls(tree):
    got = {(r["method"], r["path"]) for r in surface.routes(tree, list(APP))}
    assert got == {("GET", "/tasks/{tid}"), ("PATCH", "/tasks/{tid}"), ("GET", "/tasks/export"), ("GET", "/things/:id")}


def test_a_route_the_api_description_leaves_out_is_reported(line, urls, tree):  # noqa: F811
    s = rt.LocalStaging(urls["clean"])
    s.tree = tree
    campaign(line, s, plants=())
    got = ops(line)
    assert {o for o, r in got.items() if r["status"] == "undocumented"} == {"GET /tasks/export", "GET /things/:id"}
    assert "app/tasks.py" in got["GET /tasks/export"]["why"]


def test_every_operation_ends_with_an_answer_or_a_reason(line, urls):  # noqa: F811
    campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)
    got = ops(line)
    assert (got[READ]["status"], got[WRITE]["status"]) == ("reproduced", "reproduced")
    assert got["GET /api/projects/{project_id}"]["status"] == "blocked"
    # POST into a parent now has the cross-tenant-create shape, but this target has no task-list route to read the
    # created task back through, so the shape runs and honestly reports it could not confirm (never "nothing found").
    assert got["POST /api/projects/{project_id}/tasks"]["status"] == "inconclusive"
    assert got["POST /api/auth/register"]["status"] == "not-chosen"
    assert all(r["why"] for r in got.values() if r["status"] not in surface.ANSWERED)
    assert surface.coverage(line.con)["gaps"] == [
        "nuclei and ZAP were not run",
        "the browser proofs (cross-site scripting) were not run: this staging has no frontend",
    ]


def test_an_open_source_finding_puts_its_operations_first(line, urls, tree):  # noqa: F811
    line.con.execute(
        "INSERT INTO source_findings (fp, repo, source, first_scan, last_scan, severity, title, file, why, status,"
        " found_at) VALUES ('a', 'pilot-tasktracker', 'review', 1, 1, 'high', 'no access check', 'app/tasks.py', 'w',"
        " 'open', 0)"
    )
    chose = FakeHarness({("exploit", "exploit"): [{"probe_ops": ["GET /api/projects/{project_id}"]}]})
    s = rt.LocalStaging(urls["clean"])
    s.tree = tree
    campaign(line, s, plants=(), file=False, harness=chose)
    got = ops(line)
    assert got[READ]["status"] == got[WRITE]["status"] == "blocked"  # attacked, though the agent did not choose them
    assert got[READ]["because"] == "no access check" and got["GET /api/projects/{project_id}"]["because"] == ""


def test_several_attackers_share_the_map_and_the_budget(line, urls, tmp_path):  # noqa: F811
    line.f.spec.security.attackers = 3
    line.con = db.connect(tmp_path / "campaign.db")  # on disk, as in real use: each attacker has its own connection
    s, at_once, now, caps = rt.LocalStaging(urls["open"]), [], [0], []
    real, lock = s.prove, threading.Lock()

    def prove(out, proof, **kw):
        with lock:
            now[0] += 1
            at_once.append(now[0])
            caps.append(rt._remaining(s.scope, s.spent, s.workers)["max_requests"] * s.workers)
        time.sleep(0.05)
        try:
            return real(out, proof, **kw)
        finally:
            with lock:
                now[0] -= 1

    s.prove = prove
    [f] = campaign(line, s, plants=(), file=False)["findings"]
    assert f["ops"] == [READ, WRITE] and max(at_once) > 1
    assert max(caps) <= s.scope["max_requests"]  # together they never get more than one attacker would
    keys = {r[0] for r in line.con.execute("SELECT ticket FROM runs WHERE agent = 'exploit'")}
    assert len(keys) == 3


@pytest.fixture(scope="module")
def sibling_urls():
    return {"write_only": serve(target(write_task=True)), "read_only": serve(target(read_task=True))}


@pytest.mark.parametrize(("on_main", "verdict"), [("clean", "block"), ("write_only", "advice")])
def test_a_fix_is_also_tried_on_similar_routes(build_line, urls, sibling_urls, on_main, verdict):  # noqa: F811
    """The ticket is about reading a task. The change closes that; changing one is open."""
    line = build_line({("dev", "implement"): [dev(SUB), {"edits": [], "summary": "again"}]})
    key, _ = finding(line, sibling_urls["read_only"])
    stage(line, sibling_urls["write_only"], urls["clean"], main={**urls, **sibling_urls}[on_main])
    drive(line, key)
    got = {(c["op"], c["kind"]): c["verdict"] for c in checks(line, key)[:2]}
    assert got == {(READ, "own"): "pass", (WRITE, "sibling"): verdict}
    assert (("verify", "implement") in line.transitions(key)) == (verdict == "block")


NUCLEI = json.dumps(
    {"template-id": "x-dir", "host": "app", "matched-at": "http://app:8000/files/12",
     "info": {"name": "Listing", "severity": "medium", "classification": {"cwe-id": ["cwe-548"]}}}
)  # fmt: skip
NUCLEI += "\n" + json.dumps({"template-id": "tech", "host": "app", "info": {"name": "Server", "severity": "info"}})
ZAP = json.dumps({"site": [{"@name": "http://app:8000", "alerts": [
    {"pluginid": "10021", "name": "Header missing", "riskcode": "1", "desc": "<p>No header.</p>",
     "solution": "<p>Set it.</p>", "cweid": "693", "instances": [{"uri": "http://app:8000/api/health"}]},
    {"pluginid": "10049", "name": "Remark", "riskcode": "0"}]}]})  # fmt: skip


def test_scanner_reports_become_findings_and_a_failure_becomes_a_gap(line, urls):  # noqa: F811
    s = rt.LocalStaging(urls["clean"])
    s.scanner = lambda out, name: {"nuclei": NUCLEI, "zap": ZAP}[name]
    campaign(line, s, plants=(), file=False, scanners=True)
    got = {(f["source"], f["severity"], f["file"], f["cwe"]) for f in source_review.findings(line.con)}
    assert got == {("nuclei", "medium", "/files/{id}", "CWE-548"), ("zap", "low", "/api/health", "CWE-693")}

    def broken(out, name):
        raise RuntimeError("no image")

    s.scanner = broken
    res = campaign(line, s, plants=(), file=False, scanners=True, campaign="rt-later")
    assert sum("did not run" in g for g in res["gaps"]) == 2
    assert len(source_review.findings(line.con)) == 2  # a scanner that did not run closes nothing


def test_scanners_only_look_and_stay_on_the_campaigns_network(tmp_path):
    for name in dast.SCANNERS:
        cmd = dast.command(name, "rt-net", tmp_path, {})
        assert cmd[cmd.index("--network") + 1] == "rt-net" and "http://app:8000" in " ".join(cmd)
    assert "-S" in dast.command("zap", "n", tmp_path, {})  # its active scan stays off
    assert "intrusive" in " ".join(dast.command("nuclei", "n", tmp_path, {}))
