"""Security Lab phases 6 and 7: the console's security view, scans on request and on a schedule, and the scoreboard."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from swf_security import source_review as sr
from swf_security import view as security_view
from test_source_review import flaw, scan, tree  # noqa: F401 - tree is a fixture

from swfactory import db, security_part
from swfactory.config import load_factory
from swfactory.console import policy
from swfactory.console.app import create_app
from swfactory.mcp_server import build_server

H = {"X-Factory": "1"}
REPO = "pilot-tasktracker"


class Started:
    """Stands in for the scan's own process."""

    def __init__(self):
        self.calls, self.alive = [], False

    def __call__(self, repo, review):
        self.calls.append((repo, review))
        return self

    def poll(self):
        return None if self.alive else 0


def tick(line, start):
    line.lab.start_scan = start
    return security_view.tick(line.lab)


def attack(con, *, plants="", status="open", verified=1, clean=1, found=0.0, fixed=None, cid=None):
    cid = cid or f"rt-{con.execute('SELECT count(*) FROM redteam_campaigns').fetchone()[0]}"
    con.execute(
        "INSERT INTO redteam_campaigns (id, target, plants, started_at, status) VALUES (?, ?, ?, 0, 'done')",
        (cid, REPO, plants),
    )
    if status:
        con.execute(
            "INSERT INTO redteam_findings (campaign, title, severity, impact, ops_json, chain_dir, verified,"
            " control_clean, found_at, fixed_at, status, proofs_json)"
            " VALUES (?, 't', 'high', 'i', ?, '', ?, ?, ?, ?, ?, ?)",
            (
                cid,
                json.dumps({"ops": ["GET /x/{id}"]}),
                verified,
                clean,
                found,
                fixed,
                status,
                '[{"attack": "SEALED"}]',
            ),
        )


@pytest.fixture
def api(factory_root):
    c = TestClient(create_app(factory_root))
    c.get("/api/state")  # picks up the session cookie
    f = load_factory(factory_root)
    c.con = db.connect(f.path(f.spec.paths.state_db))
    c.scon = security_part.builtin(f, c.con).lab.con
    return c


def test_every_security_route_leaves_access_to_its_handler():
    routes = {k: v for k, v in policy.ROUTES.items() if k[1].startswith("/api/security")}
    assert len(routes) == 6 and set(routes.values()) == {"member"}  # tests/test_security_roles.py


def test_the_view_shows_flaws_and_gaps_but_never_a_proof(api):
    attack(api.scon)
    v = api.get("/api/security")
    assert v.status_code == 200 and "SEALED" not in v.text
    assert v.json()["attacks"][0]["ops"] == ["GET /x/{id}"]
    assert v.json()["repos"] == [{"repo": REPO, "status": "never scanned"}]  # not "no findings"


def test_a_report_that_did_not_hold_up_is_not_called_proven(line):
    for status in ("open", "regressed", "unverified", "duplicate"):
        attack(line.scon, status=status)
    got = {a["status"]: a["proven"] for a in security_view.attacks(line.scon, [REPO])}
    assert got == {"open": True, "regressed": True, "unverified": False}


def test_a_session_can_read_security_and_ask_for_a_scan_but_not_decide(api, factory_root):
    attack(api.scon)

    async def go():
        async with Client(build_server(factory_root)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            read = (await c.call_tool("security", {})).content[0].text
            asks = [json.loads((await c.call_tool("scan_security", {})).content[0].text) for _ in range(2)]
            return names, read, asks

    names, read, asks = asyncio.run(go())
    assert "SEALED" not in read and json.loads(read)["attacks"][0]["proven"]
    assert [a["already_asked"] for a in asks] == [False, True]
    assert db.get_control(api.scon, security_view.WANTED, "") == "mcp"
    assert not {n for n in names if "dismiss" in n or "file" in n}


def test_dismiss_and_file_from_the_console(api):
    api.scon.execute(
        "INSERT INTO source_findings (id, fp, repo, source, first_scan, last_scan, severity, title, file, why, status,"
        " found_at) VALUES (1, 'a', ?, 'semgrep', 1, 1, 'high', 'one', 'a.py', 'w', 'open', 0),"
        " (2, 'b', ?, 'semgrep', 1, 1, 'low', 'two', 'b.py', 'w', 'open', 0)",
        (REPO, REPO),
    )
    assert api.post("/api/security/source/1/dismiss", json={"reason": ""}, headers=H).status_code == 400
    assert api.post("/api/security/source/9/dismiss", json={"reason": "not real"}, headers=H).status_code == 404
    assert api.post("/api/security/source/1/dismiss", json={"reason": "not real"}, headers=H).status_code == 200
    assert api.post("/api/security/source/2/file", headers=H).json()["ticket"]
    v = api.get("/api/security").json()
    assert [f["status"] for f in v["source"]] == ["filed"]
    assert v["scoreboard"]["sources"]["semgrep"] == {"found": 2, "decided": 2, "false_alarm_rate": 0.5}


def test_a_requested_scan_runs_once_and_never_calls_a_model(line):
    line.f.spec.security.scan_review = True
    go = Started()
    assert tick(line, go) is None  # nothing asked for, no schedule
    assert security_view.request_scan(line.lab, "me") and not security_view.request_scan(line.lab, "me")
    assert tick(line, go) == REPO and go.calls == [(REPO, False)]
    assert tick(line, go) is None


def test_the_schedule_starts_one_scan_at_a_time(line):
    line.f.spec.security.scan_every_h, line.f.spec.security.scan_review = 24, True
    go = Started()
    go.alive = True
    assert tick(line, go) == REPO and go.calls == [(REPO, True)]
    line.clock.advance(25)
    assert tick(line, go) is None  # the last one is still running
    go.alive = False
    assert tick(line, go) == REPO


def test_a_scan_that_died_does_not_block_the_next_one(line):
    line.scon.execute(
        "INSERT INTO source_scans (repo, sha, status, started_at) VALUES (?, 'x', 'running', ?)", (REPO, line.clock())
    )
    security_view.request_scan(line.lab, "me")
    go = Started()
    assert tick(line, go) is None
    line.clock.advance(3)
    assert tick(line, go) == REPO
    assert line.scon.execute("SELECT status FROM source_scans").fetchone()[0] == "failed"


def test_the_scoreboard_measures_and_says_when_it_cannot(line):
    empty = security_view.scoreboard(line.lab)
    assert empty["detection_rate"] is None and empty["plants"]["idor-tasks"] == {"drills": 0, "caught": 0}
    attack(line.scon, plants="idor-tasks")
    attack(line.scon, plants="idor-tasks", status="duplicate")  # caught again: still a catch
    attack(line.scon, plants="idor-tasks", status=None)  # missed
    attack(line.scon, plants="idor-tasks", clean=0)  # seen on the clean build too: a false alarm, not a catch
    attack(line.scon, status="fixed", found=0, fixed=2 * 86400)
    b = security_view.scoreboard(line.lab)
    assert (b["drills"], b["detection_rate"]) == (4, 0.5)
    assert (b["real_flaws_fixed"], b["avg_days_to_fix"]) == (1, 2.0)


def test_the_view_carries_a_scan_from_end_to_end(line, tree):  # noqa: F811
    scan(line, tree, flaw())
    v = security_view.view(line.lab, line.clock())
    [f] = v["source"]
    assert f["file"] == "app.py" and "quote" not in f
    assert v["repos"][0]["parts_read"] == v["repos"][0]["parts"] > 0
    assert sr.summary(line.lab, REPO)["gaps"] == v["repos"][0]["gaps"]
