"""Phase 10: the release lane (deploy, canary, rollback), the incident lane and outcome metrics, on the fixture repo
with real merges into a git origin and real releases (local processes serving the repo's HTTP API).

The plan's "done when": a deliberately bad release is rolled back by the canary within the error budget, the
resulting incident ticket lands a fix, and MTTR shows on the Dashboard.
"""

import json

import pytest
import yaml
from conftest import Line
from test_phase9 import merge, ticks

from swfactory import metrics
from swfactory.release import Instance, LocalStaging
from swfactory.sentry import LocalSentry

ANSWERS = "\n".join(f"{i}. yes" for i in range(1, 6))
BAD_DIV = "\n\ndef div(a, b):\n    return a // b\n"  # div(6, 3) == 2 passes; div(1, 0) raises on staging
GOOD_DIV = "\n\ndef div(a, b):\n    return a // b if b else 0\n"


def div_change(code: str, fix: bool = False) -> dict:
    test = (
        "import unittest\n\nfrom calc import div\n\n\nclass DivTest(unittest.TestCase):\n"
        "    def test_div(self):\n        self.assertEqual(div(6, 3), 2)\n"
    )
    if fix:
        test += "\n    def test_div_by_zero(self):\n        self.assertEqual(div(1, 0), 0)\n"
    edits = [{"path": "tests/test_div.py", "action": "write", "content": test}]
    if fix:
        edits.append(
            {
                "path": "calc/__init__.py",
                "action": "replace",
                "find": "    return a // b\n",
                "content": "    return a // b if b else 0\n",
            }
        )
    else:
        edits.append({"path": "calc/__init__.py", "action": "append", "content": code})
    return {"edits": edits, "tests_added": ["tests/test_div.py"], "summary": "div", "self_review": "ok"}


@pytest.fixture
def release_root(factory_root):
    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["release"] = {"enabled": True, "staging": "local", "error_budget": 0.02, "p95_ms": 2000, "journeys": 5}
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    return factory_root


@pytest.fixture
def lines():
    made = []
    yield made
    for line in made:  # stop every release process a test left running
        for r in line.con.execute("SELECT * FROM releases WHERE ref != ''"):
            LocalStaging().stop(Instance(r["ref"], r["port"] or 0))


def release_line(root, lines, dev) -> Line:
    line = Line(root, {("dev", "implement"): dev}, hold=())
    lines.append(line)
    return line


def to_review(line, title: str, desc: str = "We need it in the calc module.") -> str:
    key = line.ticket(title=title, desc=desc)
    line.tick()
    line.say(key, ANSWERS)
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    ticks(line, 2)
    assert line.state(key) == "awaiting-review", line.state(key)
    return key


def test_phase10_done_when_a_bad_release_rolls_back_and_its_incident_lands_a_fix(release_root, lines):
    line = release_line(
        release_root,
        lines,
        lambda call: (
            div_change(GOOD_DIV, fix=True) if "Hot-fix" in call.inputs["ticket"]["title"] else div_change(BAD_DIV)
        ),
    )
    bad = to_review(line, "Add a div helper")
    merge(line, bad)  # a person merges it: the visible tests passed
    line.tick()

    # Rolled back by the canary: div(1, 0) answers 500 on staging, far over the 2% error budget.
    assert line.state(bad) == "done"
    rel = line.con.execute("SELECT * FROM releases WHERE ticket = ?", (bad,)).fetchone()
    assert rel["status"] == "rolled_back" and rel["error_rate"] > 0.02 and rel["errors"] >= 1
    assert not LocalStaging().alive(Instance(rel["ref"], rel["port"]))  # the canary is stopped
    assert ("canary", "done") in line.transitions(bad)
    assert "Rolled back release" in line.bot_comments(bad)[-1]
    inc = line.con.execute("SELECT * FROM incidents").fetchone()
    assert inc["source"] == "canary" and inc["status"] == "mitigated" and inc["cause_ticket"] == bad
    assert "GET /api/div" in inc["title"]

    # The incident opened a hot-fix ticket with the logs and a reproduction, and raised the (stand-in) Sentry alert.
    fix = inc["hotfix_ticket"]
    issue = line.tracker.get_issue(fix)
    assert issue.priority == "critical" and issue.assignee == line.f.spec.tracker.bot
    assert "curl -s -X GET '$STAGING/api/div?a=1&b=0'" in issue.description
    assert "ZeroDivisionError" in issue.description
    assert [i["title"] for i in LocalSentry(line.con, "pilot-tasktracker", line.clock).issues()] == [inc["title"]]

    # The hot-fix runs the incident lane: no questions, pre-approved spec and plan, a smaller budget; a person
    # reviews and merges it. Its own release goes through the canary and resolves the incident.
    line.clock.advance(0.5)
    ticks(line, 3)
    assert line.state(fix) == "awaiting-review"
    flags = line.orch.ticket(fix).flags
    assert flags["incident"] == inc["id"] and flags["budget_hard"] == line.f.spec.release.incident_budget_usd
    assert flags["approved_by"].startswith("the incident lane")
    assert line.con.execute("SELECT COUNT(*) FROM predictions WHERE ticket = ?", (fix,)).fetchone()[0] == 0
    line.clock.advance(0.25)
    merge(line, fix)
    line.tick()
    assert line.state(fix) == "monitor"
    rel2 = line.con.execute("SELECT * FROM releases WHERE ticket = ?", (fix,)).fetchone()
    assert rel2["status"] == "released" and rel2["errors"] == 0
    inc = line.con.execute("SELECT * FROM incidents").fetchone()
    assert inc["status"] == "resolved"
    assert LocalSentry(line.con, "pilot-tasktracker", line.clock).issues() == []
    pm = (line.f.path(line.f.spec.paths.runs) / "incidents" / str(inc["id"]) / "postmortem.md").read_text()
    assert "## Root cause" in pm and "45 min" in pm
    assert (line.f.path(line.f.spec.paths.runs) / fix / "release-note.md").exists()

    # MTTR on the Dashboard (the metrics the console serves).
    out = metrics.compute(line.con)["outcomes"]
    assert out["incidents"] == {"opened": 1, "resolved": 1, "open": 0, "mttr_h": 0.75, "time_to_mitigate_h": 0.0}
    assert out["releases"] == {"rolled_back": 1, "released": 1}


def test_a_healthy_release_becomes_stable_and_supersedes_the_previous_one(release_root, lines):
    line = release_line(release_root, lines, lambda call: div_change(GOOD_DIV))
    first = to_review(line, "Add a div helper")
    merge(line, first)
    line.tick()
    assert line.state(first) == "monitor"
    r1 = line.con.execute("SELECT * FROM releases WHERE ticket = ?", (first,)).fetchone()
    assert r1["status"] == "released" and LocalStaging().alive(Instance(r1["ref"], r1["port"]))
    line.harness.script[("dev", "implement")] = lambda call: {
        "edits": [
            {"path": "calc/__init__.py", "action": "append", "content": "\n\ndef neg(a, b):\n    return -a\n"},
            {
                "path": "tests/test_neg.py",
                "action": "write",
                "content": "import unittest\n\nfrom calc import neg\n\n\nclass N(unittest.TestCase):\n"
                "    def test_neg(self):\n        self.assertEqual(neg(2, 0), -2)\n",
            },
        ],
        "tests_added": ["tests/test_neg.py"],
        "summary": "neg",
        "self_review": "ok",
    }
    second = to_review(line, "Add a neg helper")
    merge(line, second)
    line.tick()
    statuses = [r["status"] for r in line.con.execute("SELECT status FROM releases ORDER BY id")]
    assert statuses == ["superseded", "released"]
    assert not LocalStaging().alive(Instance(r1["ref"], r1["port"]))
    assert "Released" in line.bot_comments(second)[-1]


def test_with_the_release_lane_off_a_merge_goes_straight_to_monitor(factory_root, lines):
    line = release_line(factory_root, lines, lambda call: div_change(GOOD_DIV))
    key = to_review(line, "Add a div helper")
    merge(line, key)
    line.tick()
    assert line.state(key) == "monitor" and line.con.execute("SELECT COUNT(*) FROM releases").fetchone()[0] == 0


def test_a_release_that_never_starts_escalates_with_its_logs(release_root, lines):
    from test_phase9 import push_fix

    line = release_line(release_root, lines, lambda call: div_change(GOOD_DIV))
    key = to_review(line, "Add a div helper")
    push_fix(line, "\nraise SystemExit('boom at import')\n")  # main is broken by someone else meanwhile
    line.con.execute("UPDATE tickets SET state = 'deploy' WHERE key = ?", (key,))
    line.tick()
    assert line.state(key) == "escalated"
    rel = line.con.execute("SELECT * FROM releases").fetchone()
    assert rel["status"] == "failed" and "boom at import" in json.loads(rel["canary_json"])["error"]
    assert "did not start on staging" in line.bot_comments(key)[-1]


def test_outcome_metrics_autonomy_shelf_life_and_breakdowns(release_root, lines):
    line = release_line(release_root, lines, lambda call: div_change(GOOD_DIV))
    key = to_review(line, "Add a div helper")
    merge(line, key)
    line.tick()
    out = metrics.outcomes(line.con, now=line.clock() + 86400)
    assert out["autonomy_ratio"] == 1.0 and out["autonomous"] == [key]
    assert out["shelf_life"] == {"merged": 1, "still_unchanged": 1, "median_days_until_changed": None}
    assert out["signal_to_release_h"] is not None
    assert {"dev", "pm", "lead"} <= set(out["by_agent"]) and "implement" in out["by_stage"]
    assert all(v["cost_usd"] >= 0 for v in out["by_model"].values())


def test_a_second_merge_before_the_fix_lands_is_the_same_incident_not_a_new_one(release_root, lines):
    def dev(call):
        title = call.inputs["ticket"]["title"]
        if "Hot-fix" in title:
            return div_change(GOOD_DIV, fix=True)
        if "neg" in title:
            return {
                "edits": [{"path": "calc/neg.py", "action": "write", "content": "def neg(a):\n    return -a\n"}],
                "tests_added": [],
                "summary": "neg",
                "self_review": "ok",
            }
        return div_change(BAD_DIV)

    line = release_line(release_root, lines, dev)
    bad = to_review(line, "Add a div helper")
    merge(line, bad)
    line.tick()
    rel = line.con.execute("SELECT canary_json FROM releases").fetchone()
    assert json.loads(rel[0])["stopped_early"]  # the canary stopped once the budget could no longer hold
    fix = line.con.execute("SELECT hotfix_ticket FROM incidents").fetchone()[0]
    other = to_review(line, "Add a neg helper")  # merged while the bad commit is still on main
    merge(line, other)
    line.tick()
    assert line.state(other) == "done"  # its release fails the same way and is rolled back too
    assert line.con.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 1
    hotfixes = [i for i in line.tracker.all_issues() if i.title.startswith("Hot-fix")]
    assert [i.key for i in hotfixes] == [fix]
    assert f"known incident #1; its fix is {fix}" in line.bot_comments(other)[-1]
    ticks(line, 3)
    merge(line, fix)
    line.tick()
    assert line.state(fix) == "monitor"
    assert metrics.outcomes(line.con)["incidents"]["open"] == 0


def test_a_canary_decided_before_a_crash_is_finished_not_escalated(release_root, lines):
    line = release_line(release_root, lines, lambda call: div_change(BAD_DIV))
    bad = to_review(line, "Add a div helper")
    merge(line, bad)
    line.tick()  # merged -> deploy -> canary -> rolled back -> done
    # replay the crash: the decision is written, the ticket is still in canary and no incident exists yet
    line.con.execute("DELETE FROM incidents")
    line.con.execute("UPDATE tickets SET state = 'canary' WHERE key = ?", (bad,))
    line.tick()
    assert line.state(bad) == "done"
    assert line.con.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 1


def test_a_rolled_back_charter_fix_is_not_landed(release_root, lines):
    line = release_line(release_root, lines, lambda call: div_change(BAD_DIV))
    bad = to_review(line, "Add a div helper")
    now = line.clock()
    line.con.execute("INSERT INTO charters (name) VALUES ('sentry-clean')")
    line.con.execute(
        "INSERT INTO charter_tickets (charter, ticket, objective, signal, filed_at) VALUES"
        " ('sentry-clean', ?, 'no-unresolved-sentry', 'sentry:999', ?)",
        (bad, now),
    )
    merge(line, bad)
    line.tick()
    assert line.state(bad) == "done"
    line.orch.settle_outcomes(line.f.charters["sentry-clean"])
    assert line.con.execute("SELECT outcome FROM charter_tickets").fetchone()[0] == "rejected"
    ch = line.f.charters["sentry-clean"]
    assert line.orch.measure(ch, ch.objectives[0])["value"] == 0  # the canary's alert belongs to the incident
