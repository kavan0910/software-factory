"""Who may see and act on open flaws: a person's project roles decide, repo by repo."""

import pytest
from swf_security import view as security_view
from test_projects import H, world  # noqa: F401 - world is a fixture
from test_security_view import attack

from swfactory import db, security_part
from swfactory.config import load_factory

REPO = "pilot-tasktracker"


@pytest.fixture
def lab(world):  # noqa: F811
    """One proven flaw and one source finding in the repo; Alpha has it, and Beta does not."""
    con = world["con"]
    con.execute("DELETE FROM project_repos WHERE project = 'beta'")
    con = security_part.builtin(load_factory(world["root"]), con).lab.con
    world["scon"] = con
    attack(con)
    con.execute("UPDATE redteam_findings SET ticket = 'BBB-1'")
    world["flaw"] = con.execute("SELECT id FROM redteam_findings").fetchone()[0]
    world["source"] = con.execute(
        "INSERT INTO source_findings (fp, repo, source, first_scan, last_scan, severity, cwe, title, file, line, why,"
        " fix, status, found_at) VALUES ('x', ?, 'review', 1, 1, 'high', 'CWE-89',"
        " 'A query', 'a.py', 3, 'w', 'f', 'open', 1)",
        (REPO,),
    ).lastrowid
    return world


def calls(client, w):
    return {
        "proof": client.get(f"/api/security/proof/{w['flaw']}"),
        "dismiss": client.post(f"/api/security/source/{w['source']}/dismiss", json={"reason": "no"}, headers=H),
        "file": client.post(f"/api/security/source/{w['source']}/file", headers=H),
        "scan": client.post("/api/security/scan", headers=H),
        "ask": client.post("/api/security/ask", json={"question": "What is open?"}, headers=H),
    }


def test_outside_the_project_the_flaws_do_not_exist(lab):
    v = lab["bob"].get("/api/security").json()
    assert (v["repos"], v["attacks"], v["source"], v["coverage"], v["can_act"]) == ([], [], [], None, [])
    assert v["scoreboard"]["types"] == {} and v["scoreboard"]["sources"] == {}
    got = {k: r.status_code for k, r in calls(lab["bob"], lab).items()}
    assert got == {"proof": 404, "dismiss": 404, "file": 404, "scan": 403, "ask": 403}


def test_a_viewer_reads_and_cannot_act(lab):
    lab["con"].execute("UPDATE project_members SET role = 'viewer' WHERE user_id = ?", (lab["ids"]["alice"],))
    v = lab["alice"].get("/api/security").json()
    assert len(v["attacks"]) == len(v["source"]) == 1 and v["can_act"] == []
    assert {r.status_code for r in calls(lab["alice"], lab).values()} == {403}
    assert lab["con"].execute("SELECT 1 FROM events WHERE kind = 'security_proof_viewed'").fetchone() is None


def test_an_operator_acts_on_their_own_repos(lab):
    alice, con = lab["alice"], lab["con"]
    v = alice.get("/api/security").json()
    assert v["can_act"] == [REPO] and v["attacks"][0]["ticket"] is None  # its ticket is in a project alice is not in
    got = calls(alice, lab)
    assert got["proof"].status_code == got["scan"].status_code == got["ask"].status_code == 200
    assert got["dismiss"].status_code == 400  # allowed, but the reason is too short
    assert got["file"].json()["ticket"].startswith("AAA-")  # her project's key, not the factory's first one
    asked = con.execute("SELECT detail FROM events WHERE kind = 'security_scan_asked'").fetchone()[0]
    assert "alice@example.com" in asked
    own = lab["scon"]
    assert db.get_control(own, "security_scan_queue") == REPO and not db.get_control(own, security_view.WANTED, "")


def test_a_flaw_is_never_filed_in_a_project_the_person_is_not_in(lab):
    con = lab["con"]
    con.execute("UPDATE projects SET tracker_keys = '' WHERE id = 'alpha'")
    r = lab["alice"].post(f"/api/security/source/{lab['source']}/file", headers=H)
    assert r.status_code == 400 and "ticket key" in r.json()["detail"]
    assert lab["scon"].execute("SELECT status FROM source_findings").fetchone()[0] == "open"


def test_a_filed_flaw_runs_on_its_own_repo_not_the_projects_first(line):
    con, f = line.con, line.f
    f.spec.repos["second"] = f.spec.repos[REPO].model_copy()
    con.execute("INSERT INTO project_repos (project, repo, position) SELECT id, 'second', 9 FROM projects LIMIT 1")
    fid = line.scon.execute(
        "INSERT INTO source_findings (fp, repo, source, first_scan, last_scan, severity, cwe, title, file, line, why,"
        " fix, status, found_at) VALUES ('y', 'second', 'review', 1, 1, 'high', 'CWE-89', 'A query', 'a.py', 3, 'w',"
        " 'f', 'open', 1)"
    ).lastrowid
    key = security_part.file_ticket(f, con, line.tracker, fid)
    line.orch.intake()
    assert con.execute("SELECT repo FROM tickets WHERE key = ?", (key,)).fetchone()[0] == "second"


def test_an_administrator_keeps_everything(lab):
    v = lab["admin"].get("/api/security").json()
    assert v["can_act"] == list(load_factory(lab["root"]).spec.repos) and v["attacks"][0]["ticket"] == "BBB-1"


def test_the_scoreboard_splits_by_kind_and_counts_only_real_spend(line):
    con = line.scon
    attack(con, plants="idor-tasks")
    attack(con, status="fixed", found=0.0, fixed=2 * 86400.0)
    con.execute("UPDATE redteam_findings SET cwe = 'CWE-639'")
    con.execute("INSERT INTO source_scans (repo, sha, status, started_at) VALUES (?, 'a', 'done', 1)", (REPO,))
    for harness, cost in (("fake", 9.0), ("claude-cli", 1.5)):
        line.con.execute(
            "INSERT INTO runs (ticket, agent, stage, attempt, harness, model, cost_usd, status, path, started_at)"
            " VALUES ('scan-1', ?, 's', 1, ?, 'm', ?, 'ok', '', 1)",
            (harness, harness, cost),
        )
    b = security_view.scoreboard(line.lab)
    assert b["types"]["CWE-639"] == {
        "name": "Another person's record", "drills": 1, "caught": 1, "proven": 1, "fixed": 1, "avg_days_to_fix": 2.0
    }  # fmt: skip
    assert b["cost"] == {"spent_usd": 1.5, "flaws": 1, "per_flaw_usd": 1.5}
