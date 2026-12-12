"""Phase 5: access and console. The plan's "done when": you can say "start FACT-12" from Claude Code through the MCP
and watch it move on the Blueprint screen. Here: the MCP server started through the MCP SDK's client, the one
runner woken by it, the console API the Blueprint screen reads, steering, handoff, the tick lease and the guards.
"""

import asyncio
import json
import threading
import time

from fastapi.testclient import TestClient
from mcp import Client
from test_build import SUB, dev
from test_phase3 import drive

from swfactory import db
from swfactory.cli import run_loop
from swfactory.console.app import create_app, layout
from swfactory.mcp_server import build_server
from swfactory.service import Operator

W = {"X-Factory": "1"}


def ops_for(line) -> Operator:
    return Operator(line.f, con=line.con, tracker=line.tracker, clock=line.clock)


# ---------------------------------------------------------------- the done-when


def test_phase5_done_when_start_through_mcp_moves_on_the_blueprint(factory_root):
    """An MCP client starts a ticket; the runner (woken, not polling) moves it; the Blueprint API shows it moving."""

    async def mcp_calls():
        async with Client(build_server(factory_root)) as c:
            names = sorted(t.name for t in (await c.list_tools()).tools)
            created = json.loads(
                (await c.call_tool("start_ticket", {"title": "Export tasks as CSV", "reporter": "alice"}))
                .content[0]
                .text
            )
            missing = json.loads((await c.call_tool("start_ticket", {"key": "FACT-12"})).content[0].text)
            return names, created, missing

    names, created, missing = asyncio.run(mcp_calls())
    assert {"start_ticket", "status", "steer", "pause", "resume", "report", "run_benchmark"} <= set(names)
    assert created["ok"] and created["key"] == "FACT-1"
    assert not missing["ok"] and "does not exist" in missing["error"]

    from swfactory.config import load_factory
    from swfactory.harness.fake import FakeHarness
    from swfactory.orchestrator import Orchestrator
    from swfactory.tracker import make_tracker

    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    assert db.get_control(con, "wake") == "1"  # the MCP server woke the runner instead of ticking itself
    api = TestClient(create_app(factory_root))
    assert api.get("/api/tickets").json() == []  # nothing has ticked yet

    orch = Orchestrator(f, con, make_tracker(f), FakeHarness(), notify=None)
    stopping = {"now": False}
    t = threading.Thread(target=run_loop, args=(orch, 3600, stopping, lambda *a: None), daemon=True)
    t.start()  # a long poll interval: only the wake flag can make it tick again
    deadline = time.time() + 10
    while time.time() < deadline and not api.get("/api/blueprint").json()["tickets"].get("awaiting-creator"):
        time.sleep(0.1)
    bp = api.get("/api/blueprint").json()
    assert [x["key"] for x in bp["tickets"]["awaiting-creator"]] == ["FACT-1"]
    moves = [(r["from_state"], r["to_state"]) for r in reversed(bp["recent"])]
    assert moves[:3] == [(None, "intake"), ("intake", "clarify"), ("clarify", "awaiting-creator")]
    [row] = api.get("/api/tickets").json()
    assert row["source"] == "mcp" and row["human"]

    # an answer through MCP wakes the runner again and the ticket moves on
    async def answer():
        async with Client(build_server(factory_root)) as c:
            await c.call_tool(
                "answer",
                {"key": "FACT-1", "text": "1. a file downloads\n2. title and status\n3. everyone in the project"},
            )

    asyncio.run(answer())
    deadline = time.time() + 10
    while time.time() < deadline and not api.get("/api/blueprint").json()["tickets"].get("awaiting-approval"):
        time.sleep(0.1)
    assert "FACT-1" in [x["key"] for x in api.get("/api/blueprint").json()["tickets"]["awaiting-approval"]]
    db.set_control(con, "stop", "1")
    t.join(timeout=5)
    assert db.get_control(con, "runner_heartbeat")


# ---------------------------------------------------------------- the one runner


def test_only_one_process_ticks_at_a_time(line):
    line.ticket()
    db.acquire_lease(line.con, "tick", "other-host:1", line.clock())
    assert line.tick() == {"busy": "other-host:1"}
    assert line.con.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0
    line.clock.advance(1)  # the other holder's lease expires (15 min) and the line takes it
    assert "new" in line.tick()
    assert line.con.execute("PRAGMA busy_timeout").fetchone()[0] == 10000


# ---------------------------------------------------------------- steering


def test_a_steering_note_reaches_the_next_agent_and_never_the_thread(line):
    key = line.ticket()
    line.tick()
    ops_for(line).steer(key, "Prefer the existing filter component.", by="console")
    line.say(key, "1. a\n2. b\n3. c")
    line.tick()
    spec_call = [c for c in line.harness.calls if c.role == "pm" and c.stage == "spec"][-1]
    assert spec_call.inputs["operator_notes"] == ["console: Prefer the existing filter component."]
    note = line.con.execute("SELECT * FROM steer_notes").fetchone()
    assert note["read_by"] == "pm/spec" and note["read_at"]
    assert not any("existing filter" in c.body for c in line.tracker.comments(key))
    later = [c for c in line.harness.calls if c.role == "pm"][-1]
    assert later is spec_call  # read once: the next calls don't get it again


def test_pause_and_resume_a_ticket_through_the_operator(line):
    key = line.ticket()
    line.tick()
    ops = ops_for(line)
    ops.pause(key)
    line.say(key, "1. a\n2. b\n3. c")
    line.tick()
    assert line.state(key) == "awaiting-creator"
    ops.resume(key)
    line.tick()
    assert line.state(key) == "awaiting-approval"


# ---------------------------------------------------------------- handoff


def test_handoff_to_a_person_and_back(build_line):
    line = build_line({("dev", "implement"): [{"edits": []}, {"edits": []}, {"edits": []}]})
    line.orch.f.spec.verify.perf = False
    db.set_control(line.con, "hold", "implement")
    key = drive(line, answer="1. a\n2. b")
    assert line.state(key) == "implement"
    path = line.orch.handoff(key, by="kavan")
    assert line.state(key) == "handed-off"
    hand = (path / ".factory-handoff" / "HANDOFF.md").read_text()
    assert key in hand and f"factory resume {key} --handoff" in hand
    # the person does the work in the worktree and leaves a note for the agents
    (path / "calc" / "__init__.py").write_text((path / "calc" / "__init__.py").read_text() + SUB)
    (path / "tests" / "test_sub.py").write_text(dev(SUB)["edits"][1]["content"])
    (path / ".factory-handoff" / "NOTES.md").write_text("sub() is done; QA please check negatives.")
    db.set_control(line.con, "hold", "")
    assert line.orch.resume_handoff(key) == "verify"
    t = line.orch.ticket(key)
    assert t.flags["human_edited"] and "calc/__init__.py" in t.flags["changed"]
    assert not any(".factory-handoff" in c for c in t.flags["changed"])  # handoff files never reach the PR
    line.tick()
    assert line.state(key) == "awaiting-review"
    qa = [c for c in line.harness.calls if c.role == "qa"][-1]
    assert qa.inputs["operator_notes"] == ["handoff: sub() is done; QA please check negatives."]
    assert ("handed-off", "verify") in line.transitions(key)
    assert line.events("handler_error") == []


def test_pr_ready_notification(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    drive(line, answer="1. a\n2. b")
    assert any("PR ready" in title for title, _ in line.notes)


# ---------------------------------------------------------------- the console API


def test_console_api_reads_and_guards(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive(line, answer="1. a\n2. b")
    # the console reads the factory's state DB file; point a fresh app at this line's in-memory data via a file copy
    path = line.f.path(line.f.spec.paths.state_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    line.con.execute(f"VACUUM INTO '{path}'")
    api = TestClient(create_app(line.f.root))
    rows = api.get("/api/tickets").json()
    assert rows[0]["key"] == key and rows[0]["pr"]["number"] == 1
    d = api.get(f"/api/tickets/{key}").json()
    assert d["runs"] and "report.md" in d["artifacts"] and d["scores"]
    assert all(p["predicted"] is not None for p in d["predictions"] if p["actual"])  # shown only after a reply
    run = d["runs"][0]
    rec = api.get(f"/api/tickets/{key}/runs/{run['agent']}/{run['attempt']}").json()
    assert rec["input.json"] and rec["transcript"]
    assert "Acceptance criteria" in api.get(f"/api/tickets/{key}/artifact", params={"path": "report.md"}).json()["text"]
    # files outside the ticket's run folder or the definition are never served
    assert api.get(f"/api/tickets/{key}/artifact", params={"path": "../../factory.yaml"}).status_code == 404
    assert api.get("/api/definition/file", params={"path": "../factory.yaml"}).status_code == 404
    assert api.get("/api/definition/file", params={"path": "agents/dev.yaml"}).status_code == 200
    # writes need the header and the console's own origin
    assert api.post("/api/line/pause").status_code == 403
    assert api.post("/api/line/pause", headers={**W, "Origin": "https://evil.example"}).status_code == 403
    assert api.post("/api/line/pause", headers=W).status_code == 200
    assert api.get("/api/state").json()["line"] == "paused"
    assert api.post(f"/api/tickets/{key}/steer", headers=W, json={"note": "hello"}).json()["ok"]
    assert api.post("/api/tickets/NOPE-1/steer", headers=W, json={"note": "x"}).status_code == 404
    for p in ("/api/metrics", "/api/scorers", "/api/benchmarks", "/api/definition"):
        assert api.get(p).status_code == 200, p


def test_blueprint_layout_follows_the_definition(line):
    lay = layout(line.f)
    ranks = {n["id"]: n["rank"] for n in lay["nodes"]}
    assert ranks["intake"] == 0 and ranks["clarify"] < ranks["spec"] < ranks["plan"] < ranks["implement"]
    assert ranks["verify"] < ranks["report"] < ranks["pr"] < ranks["awaiting-review"] < ranks["merged"]
    assert set(lay["globals"]) == {"blocked", "escalated", "over-budget", "handed-off"}
    assert ["verify", "implement"] in [list(e) for e in lay["back_edges"]]  # rework loops don't bend the line


def test_operator_start_by_key_and_by_title(line):
    ops = ops_for(line)
    issue = line.tracker.create("FACT", "Existing ticket", "", "dana", "Story")
    r = ops.start_ticket(key=issue.key, source="console")
    assert r["ok"] and line.tracker.get_issue(issue.key).assignee == line.f.spec.tracker.bot
    r2 = ops.start_ticket(title="Brand new", reporter="erin", source="cli")
    assert r2["ok"] and r2["key"] == "FACT-2"
    assert ops.start_ticket()["ok"] is False
    line.tick()
    sources = {r["key"]: json.loads(r["flags_json"])["source"] for r in line.con.execute("SELECT * FROM tickets")}
    assert sources == {"FACT-1": "console", "FACT-2": "cli"}


def test_a_ticket_key_cannot_climb_out_of_runs(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive(line, answer="1. a\n2. b")
    path = line.f.path(line.f.spec.paths.state_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    line.con.execute(f"VACUUM INTO '{path}'")
    api = TestClient(create_app(line.f.root))
    for bad in ("..", "%2E%2E", "..%2F", "NOPE-1"):
        r = api.get(f"/api/tickets/{bad}/artifact", params={"path": "factory.yaml"})
        assert "self_improvement" not in r.text, bad  # never the definition, however the key is spelled
        assert r.status_code == 404 or r.headers["content-type"].startswith("text/html"), bad  # 404 or the UI shell
        assert "self_improvement" not in api.get(f"/api/tickets/{bad}/runs/x/1").text, bad
    assert api.get(f"/api/tickets/{key}/runs/../../1").status_code == 404
    assert api.get(f"/api/tickets/{key}/artifact", params={"path": "report.md"}).status_code == 200


def test_a_long_tick_keeps_its_lease_and_the_runner_looks_alive(line):
    key = line.ticket()
    real_step = line.orch.step

    def slow_step(k):  # 10 minutes a step: three steps outlast the 15-minute lease within one tick
        line.clock.advance(10 / 60)
        real_step(k)

    line.orch.step = slow_step
    seen = {}

    def spy(*a, **kw):
        seen["holder"] = db.acquire_lease(line.con, "tick", "intruder:9", line.clock())

    line.orch.h_awaiting_creator = lambda t: spy()
    db.set_control(line.con, "runner_heartbeat", "0")
    line.tick()
    assert seen["holder"] == line.orch.owner  # still ours after 18+ minutes: a stray `factory tick` can't take over
    assert float(db.get_control(line.con, "runner_heartbeat")) > 0
    assert line.state(key) == "awaiting-creator"


def test_handoff_is_refused_before_there_is_a_plan(line):
    key = line.ticket()
    line.tick()
    import pytest

    with pytest.raises(ValueError, match="approved plan"):
        line.orch.handoff(key)
    assert line.state(key) == "awaiting-creator"


def test_demo_pacing_never_sticks(factory_root):
    from swfactory.cli import main
    from swfactory.config import load_factory

    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    db.set_control(con, "step_delay", "1.2")  # left behind by a demo run
    db.set_control(con, "stop", "1")
    con.execute("UPDATE control SET value = '1' WHERE key = 'stop'")
    import swfactory.cli as cli

    cli.run_loop = lambda *a, **k: None  # don't actually loop
    assert main(["--root", str(factory_root), "run"]) == 0
    assert db.get_control(con, "step_delay") == "0"
