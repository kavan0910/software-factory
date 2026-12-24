"""Security Lab: abuse cases at planning, lessons from fixed flaws, the standing goal, and the console's database."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from swf_security import campaign as rt
from swf_security import view as security_view
from test_build import ANSWER_ALL, SUB, dev
from test_phase7 import campaign
from test_security_loop import no_rate_limit, urls  # noqa: F401 - fixtures

from swfactory import brevity, db
from swfactory.console.app import create_app
from swfactory.schemas import Spec

SPEC = {
    "summary": "Share a task",
    "criteria": [{"given": "a member", "when": "they share", "then": "a link exists"}],
    "abuse_cases": ["someone outside the project opens the link"],
}


def test_abuse_cases_reach_the_creator_the_hidden_tests_and_the_security_review(build_line):
    line = build_line({("pm", "spec"): [SPEC], ("dev", "implement"): [dev(SUB)]})
    key = line.ticket()
    line.tick()
    line.say(key, ANSWER_ALL)
    line.tick()
    assert any("Must be refused:\n- someone outside" in c for c in line.bot_comments(key))
    for said in ("/approve", "/approve-plan"):
        line.say(key, said)
        line.tick()
    for _ in range(4):
        line.tick()
    seen = {(c.role, c.stage): c.inputs for c in line.harness.calls}
    assert seen[("security", "verify")]["abuse_cases"] == SPEC["abuse_cases"]
    assert seen[("dev", "implement")]


def test_a_long_spec_keeps_its_first_abuse_case():
    long = Spec(**{**SPEC, "criteria": SPEC["criteria"] * 8, "assumptions": ["a"] * 5, "out_of_scope": ["b"],
                   "abuse_cases": ["one", "two", "three"]})  # fmt: skip
    fitted, trimmed = brevity.fit_spec(long)
    assert trimmed and fitted.abuse_cases[0] == "one" and len(fitted.criteria) == 8
    assert len(brevity.render_spec(fitted)) <= brevity.MAX_SPEC_LINES


def lessons(line):
    return [dict(r) for r in line.con.execute("SELECT * FROM lessons WHERE why LIKE 'security finding%'")]


def test_a_fixed_flaw_becomes_one_pending_lesson_without_the_proof(line, urls):  # noqa: F811
    [f] = campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)["findings"]
    assert lessons(line) == []
    for _ in range(2):
        rt.verify_fixed(line.lab, rt.LocalStaging(urls["clean"]), f["id"])
    [got] = lessons(line)
    assert got["status"] == "pending" and got["repo"] == "pilot-tasktracker" and "a tasks record" in got["text"]
    assert not any(w in got["text"] for w in ("{secret}", "Bearer", "attacker", "PATCH"))


def test_a_drills_planted_flaw_teaches_nothing(line, urls):  # noqa: F811
    s = rt.LocalStaging(urls["open"], control=urls["clean"])
    [f] = campaign(line, s, file=False)["findings"]
    rt.verify_fixed(line.lab, rt.LocalStaging(urls["clean"]), f["id"])
    assert lessons(line) == []


@pytest.fixture
def goal(line):
    line.scon.executemany(
        "INSERT INTO source_findings (id, fp, repo, source, first_scan, last_scan, severity, title, file, why, status,"
        " found_at) VALUES (?, ?, 'pilot-tasktracker', 'semgrep', 1, 1, ?, ?, 'a.py', 'w', 'open', 0)",
        [(1, "a", "high", "id joined into a query"), (2, "b", "low", "old header")],
    )
    return line


def test_the_standing_goal_files_a_flaw_once_and_ignores_small_ones(goal):
    first = goal.orch.charter_beat("no-open-flaws")
    [key] = first["filed"]
    assert first["met"] == 0 and "id joined into a query" in goal.tracker.get_issue(key).title
    assert [tuple(r) for r in goal.scon.execute("SELECT status, ticket FROM source_findings ORDER BY id")] == [
        ("filed", key),
        ("open", None),
    ]
    calls = len(goal.harness.calls)
    again = goal.orch.charter_beat("no-open-flaws")
    assert again["filed"] == [] and again["met"] == 0  # filed is not fixed: the goal is still not met
    assert len(goal.harness.calls) == calls  # and nothing new to file costs no model call


def test_the_standing_goal_never_files_on_a_public_tracker(goal):
    goal.orch.tracker.public = lambda project: True
    out = goal.orch.charter_beat("no-open-flaws")
    assert out["filed"] == [] and out["met"] == 0
    assert security_view.goal(goal.scon, "pilot-tasktracker", "high")["value"] == 1


def test_many_requests_at_once_never_break_the_console(factory_root):
    """One connection shared by the request threads failed now and then with "bad parameter or other API misuse"."""
    api = TestClient(create_app(factory_root))
    paths = ["/api/state", "/api/tickets", "/api/blueprint", "/api/security"] * 60
    with ThreadPoolExecutor(16) as pool:
        got = list(pool.map(lambda p: api.get(p).status_code, paths))
    assert set(got) == {200}


def test_each_thread_has_its_own_connection_to_the_same_data(tmp_path):
    con = db.connect_per_thread(tmp_path / "x.db")
    db.set_control(con, "k", "v")
    with ThreadPoolExecutor(1) as pool:
        other, value = pool.submit(lambda: (id(con._con()), db.get_control(con, "k"))).result()
    assert other != id(con._con()) and value == "v" and json.dumps(value)
