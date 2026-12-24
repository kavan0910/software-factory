"""Phase 9: missions (R6.2) and charter managers (R6.1), on the fixture repo with real git merges into origin.

The plan's "done when": a three-feature mission finishes with its milestones closed in order, and a charter
("no unresolved Sentry issues") files and lands a fix ticket on its own heartbeat.
"""

import json
import subprocess
import tempfile
from pathlib import Path

import httpx
import yaml
from conftest import Line

from swfactory import brevity, db
from swfactory import charters as C
from swfactory import missions as MS
from swfactory.config import validate
from swfactory.schemas import MissionPlan
from swfactory.sentry import LocalSentry, SentryApi
from swfactory.workspace import branch_for

PARENT = ("Add sub, mul and div to calc", "Three arithmetic helpers next to add, one after another.")
SENTINEL = "MILESTONE_SENTINEL_4411"
CODE = {
    "sub": "\n\ndef sub(a, b):\n    return a - b\n",
    "mul": "\n\ndef mul(a, b):\n    return a * b\n",
    "div": "\n\ndef div(a, b):\n    return a / b if b else 0\n",
}
WRONG_SUB = "\n\ndef sub(a, b):\n    return abs(a - b)\n"  # passes sub(5, 3) == 2, fails the milestone's sub(0, 4)
MISSION = {
    "summary": "sub, then mul, then div",
    "milestones": [
        {"id": "M1", "title": "sub", "goal": "sub works for any order of arguments"},
        {"id": "M2", "title": "mul", "goal": "mul works"},
        {"id": "M3", "title": "div", "goal": "div works and dividing by zero returns 0"},
    ],
    "children": [
        {"id": "C1", "title": "Add sub to calc", "milestone": "M1"},
        {"id": "C2", "title": "Add mul to calc", "milestone": "M2", "depends_on": ["C1"]},
        {"id": "C3", "title": "Add div to calc", "milestone": "M3", "depends_on": ["C2"]},
    ],
}


def scenario(n: int, fn: str, body: str) -> dict:
    return {
        "criterion": n,
        "name": f"test_m{n}_{fn}.py",
        "content": f"# {SENTINEL}\nimport unittest\n\nfrom calc import {fn}\n\n\nclass M(unittest.TestCase):\n"
        f"    def test_it(self):\n        {body}\n",
    }


SEAL = {
    "scenarios": [
        scenario(1, "sub", "self.assertEqual(sub(0, 4), -4)"),
        scenario(2, "mul", "self.assertEqual(mul(3, 4), 12)"),
        scenario(3, "div", "self.assertEqual((div(8, 2), div(1, 0)), (4, 0))"),
    ]
}


def change(fn: str, code: str) -> dict:
    test = (
        f"import unittest\n\nfrom calc import {fn}\n\n\nclass T(unittest.TestCase):\n"
        f"    def test_{fn}(self):\n        self.assertTrue(callable({fn}))\n"
    )
    return {
        "edits": [
            {"path": "calc/__init__.py", "action": "append", "content": code},
            {"path": f"tests/test_{fn}.py", "action": "write", "content": test},
        ],
        "tests_added": [f"tests/test_{fn}.py"],
        "summary": f"Add {fn}.",
        "self_review": "Plain function.",
    }


def mission_line(factory_root, code=CODE):
    tpm = {"work_type": "small feature", "size": "XL", "oversized": True, "reason": "three features"}

    def qa_seal(call):
        return SEAL if "milestones" in call.inputs else {"scenarios": []}

    def dev(call):
        title = call.inputs["ticket"]["title"]
        fn = next(f for f in code if f in title)
        return change(fn, code[fn])

    script = {
        ("tpm", "clarify"): [tpm],
        ("lead", "mission-plan"): [MISSION],
        ("qa", "seal"): qa_seal,
        ("dev", "implement"): dev,
    }
    return Line(factory_root, script, hold=())


def merge(line, key: str) -> None:
    """A person merges the child's PR: really merge its branch into origin main, then the host says MERGED."""
    with tempfile.TemporaryDirectory() as tmp:
        git = lambda *a: subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True)  # noqa: E731
        git("clone", "-q", str(line.origin), ".")
        git("fetch", "-q", "origin", branch_for(key))
        git("-c", "user.name=p", "-c", "user.email=p@p", "merge", "-q", "--no-ff", "-m", f"Merge {key}", "FETCH_HEAD")
        git("push", "-q", "origin", "main")
    pr = next(p for p in line.githost.prs.values() if p["branch"] == branch_for(key))
    pr["review"], pr["state"] = "APPROVED", "MERGED"


def push_fix(line, code: str) -> None:
    """A person commits straight to main (e.g. after a milestone check failed)."""
    with tempfile.TemporaryDirectory() as tmp:
        git = lambda *a: subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True)  # noqa: E731
        git("clone", "-q", str(line.origin), ".")
        p = Path(tmp) / "calc" / "__init__.py"
        p.write_text(p.read_text() + code)
        git("-c", "user.name=p", "-c", "user.email=p@p", "commit", "-qam", "fix")
        git("push", "-q", "origin", "main")


def ticks(line, n=4):
    for _ in range(n):
        line.tick()


def child(line, parent: str, cid: str) -> str | None:
    r = line.con.execute("SELECT ticket FROM mission_children WHERE parent = ? AND child_id = ?", (parent, cid))
    return r.fetchone()[0]


def start_mission(line) -> str:
    key = line.ticket(*PARENT)
    line.tick()
    assert line.state(key) == "awaiting-mission-approval"
    assert "/approve-mission" in line.bot_comments(key)[-1] and "M2 · mul" in line.bot_comments(key)[-1]
    line.say(key, "/approve-mission")
    line.tick()
    assert line.state(key) == "mission"
    return key


# ---------------------------------------------------------------- missions


def test_phase9_done_when_a_three_feature_mission_closes_its_milestones_in_order(factory_root):
    line = mission_line(factory_root)
    parent = start_mission(line)
    order = []
    for cid in ("C1", "C2", "C3"):
        key = child(line, parent, cid)
        assert key, f"{cid} was not filed"
        # a child is filed only once the previous one has landed and its milestone closed
        later = [c for c in ("C1", "C2", "C3") if c > cid]
        assert all(child(line, parent, c) is None for c in later)
        ticks(line)
        assert line.state(key) == "awaiting-review", (cid, line.state(key))
        merge(line, key)
        ticks(line, 3)
        order += [json.loads(e["detail"])["milestone"] for e in line.events("milestone_closed")][len(order) :]
    assert order == ["M1", "M2", "M3"]
    assert line.state(parent) == "done"
    assert "Mission done" in line.bot_comments(parent)[-1]
    closed = [e["at"] for e in line.events("milestone_closed")]
    assert closed == sorted(closed)
    # the last check re-ran every milestone's sealed scenarios on main: 3 scenarios, all green
    m3 = line.con.execute("SELECT result_json FROM mission_milestones WHERE milestone = 'M3'").fetchone()[0]
    assert [r["ok"] for r in json.loads(m3)["results"]] == [True, True, True]
    # the children asked no questions and were approved by the mission; their Devs never saw a milestone scenario
    for cid in ("C1", "C2", "C3"):
        k = child(line, parent, cid)
        flags = line.orch.ticket(k).flags
        assert flags["mission"] == parent and flags["approved_by"] == f"/approve-mission on {parent}"
        assert line.con.execute("SELECT COUNT(*) FROM predictions WHERE ticket = ?", (k,)).fetchone()[0] == 0
    for c in line.harness.calls:
        if c.role == "dev":
            assert SENTINEL not in json.dumps(c.inputs)
    view = MS.view(line.con, parent)
    assert [m["status"] for m in view["milestones"]] == ["closed"] * 3
    assert [c["state"] for c in view["children"]] == ["monitor"] * 3


def test_a_milestone_stays_open_while_its_sealed_check_fails_on_main(factory_root):
    line = mission_line(factory_root, code={**CODE, "sub": WRONG_SUB})
    parent = start_mission(line)
    c1 = child(line, parent, "C1")
    ticks(line)
    merge(line, c1)
    ticks(line, 3)
    assert line.events("milestone_failing") and not line.events("milestone_closed")
    assert child(line, parent, "C2") is None  # nothing more is filed while M1 is open
    assert "Milestone M1 is not closed" in line.bot_comments(parent)[-1]
    n = len(line.events("milestone_failing"))
    ticks(line, 2)
    assert len(line.events("milestone_failing")) == n  # main didn't move: not re-run every tick
    push_fix(line, "\n\ndef sub(a, b):  # noqa: F811\n    return a - b\n")  # a person fixes main
    ticks(line, 2)
    assert [json.loads(e["detail"])["milestone"] for e in line.events("milestone_closed")] == ["M1"]
    assert child(line, parent, "C2")


def test_feedback_revises_the_mission_and_an_unsplittable_ticket_is_rejected(factory_root):
    line = mission_line(factory_root)
    line.harness.script[("lead", "mission-plan")] = [MISSION, MISSION]
    key = line.ticket(*PARENT)
    line.tick()
    line.say(key, "Please do div before mul.")
    line.tick()
    assert line.state(key) == "awaiting-mission-approval"
    lead = [c for c in line.harness.calls if c.role == "lead" and c.stage == "mission-plan"]
    assert lead[-1].inputs["feedback"] == "Please do div before mul."
    rewrite = Line(factory_root)
    k2 = rewrite.ticket("Rewrite the entire app in Rust", "A complete redesign of the whole app.")
    rewrite.tick()
    assert rewrite.state(k2) == "rejected" and "even as a mission" in rewrite.bot_comments(k2)[-1]


def test_mission_graph_is_checked_in_code():
    def plan(children, milestones=("M1", "M2")):
        return MissionPlan.model_validate(
            {
                "milestones": [{"id": m, "title": f"milestone {m}", "goal": "g"} for m in milestones],
                "children": children,
            }
        )

    ok = plan(
        [
            {"id": "C1", "title": "one", "milestone": "M1"},
            {"id": "C2", "title": "two", "milestone": "M2", "depends_on": ["C1"]},
        ]
    )
    assert MS.validate(ok) == []
    cyc = plan(
        [
            {"id": "C1", "title": "one", "milestone": "M1", "depends_on": ["C2"]},
            {"id": "C2", "title": "two", "milestone": "M1", "depends_on": ["C1"]},
        ],
        ("M1",),
    )
    assert "the dependencies have a cycle" in MS.validate(cyc)
    later = plan(
        [
            {"id": "C1", "title": "one", "milestone": "M1", "depends_on": ["C2"]},
            {"id": "C2", "title": "two", "milestone": "M2"},
        ]
    )
    assert any("later milestone" in p for p in MS.validate(later))
    empty = plan([{"id": "C1", "title": "one", "milestone": "M1"}, {"id": "C2", "title": "two", "milestone": "M1"}])
    assert "milestone M2 has no child tickets" in MS.validate(empty)


def test_an_invalid_mission_escalates_instead_of_filing(factory_root):
    line = mission_line(factory_root)
    bad = json.loads(json.dumps(MISSION))
    bad["children"][0]["depends_on"] = ["C3"]
    line.harness.script[("lead", "mission-plan")] = [bad]
    key = line.ticket(*PARENT)
    line.tick()
    assert line.state(key) == "escalated" and "not a valid graph" in line.bot_comments(key)[-1]
    assert line.con.execute("SELECT COUNT(*) FROM mission_children").fetchone()[0] == 0


def test_approve_mission_is_its_own_command():
    assert brevity.command("/approve-mission") == "approve-mission"
    assert brevity.command("/approve") == "approve"
    assert brevity.strip_commands("/approve-mission\nlooks good") == "looks good"


def test_a_child_whose_pr_is_closed_is_surfaced_on_the_parent(factory_root):
    line = mission_line(factory_root)
    parent = start_mission(line)
    c1 = child(line, parent, "C1")
    ticks(line)
    next(p for p in line.githost.prs.values() if p["branch"] == branch_for(c1))["state"] = "CLOSED"
    ticks(line, 2)
    assert line.orch.ticket(c1).flags.get("pr_closed")
    assert any("closed without merging" in b for b in line.bot_comments(parent))


# ---------------------------------------------------------------- charters


def charter_line(factory_root, **over) -> Line:
    p = factory_root / "charters" / "sentry-clean.yaml"
    cfg = yaml.safe_load(p.read_text())
    cfg.update({"enabled": True, **over})
    p.write_text(yaml.safe_dump(cfg, sort_keys=False))
    fix = change("div", "\n\ndef div(a, b):\n    return a / b if b else 0\n")
    return Line(factory_root, {("dev", "implement"): [fix]}, hold=())


def drive_charter_ticket(line, key):
    line.tick()
    line.say(key, "\n".join(f"{i}. yes" for i in range(1, 6)))
    line.tick()
    line.say(key, "/approve")
    line.tick()
    assert line.orch.ticket(key).flags["plan_level"] == "L0"  # a charter's tickets wait for the plan approval
    line.say(key, "/approve-plan")
    ticks(line, 2)


def test_phase9_done_when_a_charter_files_and_lands_a_fix_on_its_own_heartbeat(factory_root):
    line = charter_line(factory_root)
    sentry = LocalSentry(line.con, "pilot-tasktracker", line.clock)
    issue = sentry.add("ZeroDivisionError: division by zero", "calc.div")
    line.tick()  # the first heartbeat is due at once
    filed = line.con.execute("SELECT ticket, signal FROM charter_tickets").fetchall()
    assert [(r["signal"]) for r in filed] == [f"sentry:{issue}"]
    key = filed[0]["ticket"]
    issue_row = line.tracker.get_issue(key)
    assert issue_row.reporter == "alice" and issue_row.assignee == line.f.spec.tracker.bot
    assert "sentry-clean charter" in issue_row.description
    # no second ticket for the same evidence, and no beat before the heartbeat comes round
    line.clock.advance(0.5)
    line.tick()
    assert line.con.execute("SELECT beats FROM charters").fetchone()[0] == 1
    drive_charter_ticket(line, key)
    assert line.state(key) == "awaiting-review"
    pr = next(iter(line.githost.prs.values()))
    pr["review"], pr["state"] = "APPROVED", "MERGED"  # a person lands it
    line.tick()
    assert line.state(key) == "monitor"
    line.clock.advance(1)  # the next heartbeat
    line.tick()
    assert sentry.issues() == []  # the stand-in marks the issue resolved by the merged fix
    [status] = [c for c in C.status(line.f, line.con) if c["name"] == "sentry-clean"]
    assert status["objectives"][0]["met"] and status["beats"] == 2
    assert status["tickets"][0]["outcome"] == "landed"
    assert [h["met"] for h in status["history"]] == [0, 1]
    wiki = (line.f.path(line.f.spec.paths.runs) / "charters" / "sentry-clean" / "wiki.md").read_text()
    assert "Filed: " + key in wiki and "1/1 objectives met" in wiki
    charter_runs = [c for c in line.harness.calls if c.role == "charter"]
    assert len(charter_runs) == 1  # the met beat costs nothing: no model call
    assert line.f.agents["charter"].tools == [] and "edits" not in line.f.agents["charter"].outputs.values()


def test_a_charter_pauses_after_three_rejections_in_a_row(factory_root):
    line = charter_line(factory_root)
    now = line.clock()
    for i in range(3):
        k = f"FACT-{90 + i}"
        line.con.execute(
            "INSERT INTO tickets (key, repo, title, creator, state, state_since, created_at, updated_at)"
            " VALUES (?, 'pilot-tasktracker', 't', 'alice', 'rejected', ?, ?, ?)",
            (k, now, now, now),
        )
        line.con.execute(
            "INSERT INTO charter_tickets (charter, ticket, objective, filed_at) VALUES"
            " ('sentry-clean', ?, 'no-unresolved-sentry', ?)",
            (k, now + i),
        )
    LocalSentry(line.con, "pilot-tasktracker", line.clock).add("KeyError", "app.x")
    line.tick()
    row = line.con.execute("SELECT status, paused_reason FROM charters").fetchone()
    assert row["status"] == "paused" and "3 tickets in a row" in row["paused_reason"]
    assert line.con.execute("SELECT COUNT(*) FROM charter_tickets").fetchone()[0] == 3  # nothing new filed


def test_open_ticket_cap_budget_and_disabled_charters(factory_root):
    line = charter_line(factory_root, scope={"max_open_tickets": 1, "issue_type": "Bug"})
    s = LocalSentry(line.con, "pilot-tasktracker", line.clock)
    s.add("KeyError: 'x'", "app.a")
    s.add("TypeError: bad", "app.b")
    out = line.orch.charter_beat("sentry-clean")
    assert len(out["filed"]) == 1 and "open-ticket cap" in out["dropped"][0]
    cheap = charter_line(factory_root, scope={"budget_usd_per_heartbeat": 0.000001, "issue_type": "Bug"})
    LocalSentry(cheap.con, "pilot-tasktracker", cheap.clock).add("KeyError", "app.c")
    out = cheap.orch.charter_beat("sentry-clean")
    assert out["filed"] == [] and cheap.con.execute("SELECT status FROM charters").fetchone()[0] == "paused"
    off = charter_line(factory_root, enabled=False)
    LocalSentry(off.con, "pilot-tasktracker", off.clock).add("KeyError", "app.d")
    off.tick()
    assert off.con.execute("SELECT COUNT(*) FROM charters").fetchone()[0] == 0


def test_command_and_metric_objectives_are_measured_in_code(factory_root):
    line = charter_line(
        factory_root,
        objectives=[
            {"id": "calc-imports", "desc": "calc imports", "kind": "command", "run": "python3 -c 'import calc'"},
            {
                "id": "calc-has-div",
                "desc": "calc has div",
                "kind": "command",
                "run": "python3 -c 'from calc import div'",
            },
            {
                "id": "some-merged",
                "desc": "at least one merged PR",
                "kind": "metric",
                "metric": "merged",
                "op": ">=",
                "target": 1,
            },
        ],
    )
    ch = line.f.charters["sentry-clean"]
    res = {o.id: line.orch.measure(ch, o) for o in ch.objectives}
    assert res["calc-imports"]["met"] and not res["calc-has-div"]["met"]
    assert "ImportError" in res["calc-has-div"]["evidence"][0]["detail"]
    assert res["some-merged"]["value"] == 0 and not res["some-merged"]["met"]


def test_charter_files_are_validated(factory_root):
    p = factory_root / "charters" / "bad.yaml"
    p.write_text(
        yaml.safe_dump(
            {
                "name": "bad",
                "title": "t",
                "owner": "a",
                "repo": "nope",
                "heartbeat_min": 5,
                "objectives": [{"id": "x", "desc": "d", "kind": "command"}],
            }
        )
    )
    problems = validate(factory_root)
    assert any("heartbeat_min" in x for x in problems)
    p.write_text(
        yaml.safe_dump(
            {
                "name": "bad",
                "title": "t",
                "owner": "a",
                "repo": "nope",
                "objectives": [{"id": "x", "desc": "d", "kind": "command"}],
            }
        )
    )
    problems = validate(factory_root)
    assert any("repo 'nope'" in x for x in problems) and any("needs `run`" in x for x in problems)


def test_sentry_api_adapter_reads_unresolved_issues():
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/0/projects/acme/pilot/issues/" and req.url.params["query"] == "is:unresolved"
        assert req.headers["Authorization"] == "Bearer t0k"
        return httpx.Response(
            200,
            json=[
                {
                    "id": "42",
                    "title": "ZeroDivisionError",
                    "culprit": "calc.div",
                    "count": "7",
                    "level": "error",
                    "firstSeen": "2026-12-12T00:00:00Z",
                }
            ],
        )

    api = SentryApi("https://sentry.example", "acme", "pilot", "t0k", transport=httpx.MockTransport(handler))
    assert api.issues() == [
        {
            "id": "42",
            "title": "ZeroDivisionError",
            "culprit": "calc.div",
            "count": 7,
            "level": "error",
            "first_seen": "2026-12-12T00:00:00Z",
        }
    ]


def test_the_shipped_charter_is_disabled(knows, secures):
    from swfactory.config import load_factory

    f = load_factory(Path(__file__).resolve().parents[1])
    assert f.charters["sentry-clean"].enabled is False
    assert db  # (imported for fixtures that seed tables)


def test_operator_console_and_metrics_show_missions_and_charters(factory_root):
    from fastapi.testclient import TestClient

    from swfactory import metrics
    from swfactory.console.app import create_app
    from swfactory.service import Operator

    line = mission_line(factory_root)
    parent = start_mission(line)
    ops = Operator(line.f, line.con, line.tracker, clock=line.clock)
    assert [m["id"] for m in ops.mission(parent)["milestones"]] == ["M1", "M2", "M3"]
    assert ops.status(parent)["mission"]["children"][0]["ticket"] == child(line, parent, "C1")
    assert ops.sentry_add("KeyError: 'x'", "app.y")["stand_in"]
    assert ops.charter_set("sentry-clean", False)["status"] == "paused"
    assert ops.charter_set("sentry-clean", True)["status"] == "active"
    m = metrics.compute(line.con)
    assert m["missions"][parent] == {"milestones": 3, "closed": 0} and m["charters"]["sentry-clean"]["beats"] == 0
    path = line.f.path(line.f.spec.paths.state_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    line.con.execute(f"VACUUM INTO '{path}'")
    api = TestClient(create_app(line.f.root))
    assert api.get(f"/api/tickets/{parent}").json()["mission"]["milestones"][0]["id"] == "M1"
    assert "sentry-clean" in [c["name"] for c in api.get("/api/charters").json()]
    assert api.post("/api/charters/sentry-clean/pause").status_code == 403  # write guard
    assert api.post("/api/charters/nope/pause", headers={"X-Factory": "1"}).status_code == 404
    lay = api.get("/api/blueprint").json()
    assert all(f'"{s}"' in json.dumps(lay) for s in ("mission-plan", "awaiting-mission-approval", "mission"))


def test_children_carry_only_their_own_scope_and_are_not_resized_as_the_parent(factory_root):
    # The default (unscripted) TPM: the parent's description says "new service", which makes it XL. Children must
    # not inherit that text, or every child would be rejected as oversized and the mission would hang.
    def seal_each(call):  # one trivial sealed check per milestone: a mission with an unchecked milestone won't start
        ms = call.inputs.get("milestones") or []
        return {
            "scenarios": [
                {
                    "criterion": m["criterion"],
                    "name": f"test_m{m['criterion']}.py",
                    "content": "def test_ok():\n    pass\n",
                }
                for m in ms
            ]
        }

    script = {("dev", "implement"): lambda call: change("sub", CODE["sub"]), ("qa", "seal"): seal_each}
    line = Line(factory_root, script, hold=())
    key = line.ticket("Add sub, mul and div to calc", "This is a new service for arithmetic: sub, mul and div.")
    line.tick()
    assert line.state(key) == "awaiting-mission-approval"
    line.say(key, "/approve-mission")
    ticks(line, 3)
    c1 = child(line, key, "C1")
    assert "new service" not in line.tracker.get_issue(c1).description
    assert line.state(c1) not in ("rejected", "mission-plan")
    assert line.orch.ticket(c1).flags["mission_context"]["parent"] == key


def test_an_approval_survives_a_failure_while_starting_the_mission(factory_root):
    line = mission_line(factory_root)
    calls = {"n": 0}

    def flaky(call):
        if "milestones" in call.inputs:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("network blip while sealing")
            return SEAL
        return {"scenarios": []}

    line.harness.script[("qa", "seal")] = flaky
    key = line.ticket(*PARENT)
    line.tick()
    line.say(key, "/approve-mission")
    line.tick()
    assert line.state(key) == "awaiting-mission-approval" and line.events("handler_error")
    line.tick()  # no second /approve-mission needed
    assert line.state(key) == "mission" and calls["n"] == 2


def test_mission_children_are_not_trust_evidence_and_can_be_refiled(factory_root):
    from swfactory.service import Operator

    line = mission_line(factory_root)
    parent = start_mission(line)
    c1 = child(line, parent, "C1")
    ticks(line)
    row = line.con.execute("SELECT streak FROM trust WHERE user = 'alice'").fetchone()
    assert row is None or row["streak"] == 0  # an auto-approved child plan is not a clean approval by a person
    next(p for p in line.githost.prs.values() if p["branch"] == branch_for(c1))["state"] = "CLOSED"
    ticks(line, 2)
    ops = Operator(line.f, line.con, line.tracker, clock=line.clock)
    r = ops.mission_refile(parent, "C1")
    assert r["ok"] and r["old_ticket"] == c1
    line.tick()
    assert child(line, parent, "C1") not in (None, c1)
