"""What the first real-model runs got wrong, replayed: hidden tests that could never pass, a Dev that could not see the
file it had to fix, inputs cut without a word, and an error retried 153 times."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_build import SUB, dev, drive_to_implement

from swfactory import credentials, db, retry
from swfactory.build import MAX_DIFF_CHARS, MAX_FILE_CHARS, Context, context_files, split_diff, unseen_rewrites
from swfactory.config import load_factory
from swfactory.harness.base import RealCallsDisabled
from swfactory.schemas import Edit, Plan


def unit(body: str) -> str:
    return f"import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        {body}\n"


GOOD = {"criterion": 1, "name": "test_sealed_sub.py", "content": unit("self.assertEqual(calc.sub(5, 3), 2)")}
LOST = {"criterion": 1, "name": "test_sealed_sub.py", "content": unit("calc.make_data(); calc.sub(5, 3)")}
SETUP_OK = {"name": "test_sealed_setup.py", "content": unit("self.assertEqual(calc.add(1, 1), 2)")}
SETUP_BROKEN = {"name": "test_sealed_setup.py", "content": unit("calc.make_data()  # no such helper")}


def details(line, kind: str) -> list[dict]:
    return [json.loads(e["detail"]) for e in line.events(kind)]


def dev_inputs(line, attempt: int) -> dict:
    root = line.f.path(line.f.spec.paths.runs)
    return json.loads(next(root.glob(f"*/dev/{attempt}/input.json")).read_text())


# ------------------------------------------------------------------ hidden tests whose own setup is broken


def test_a_broken_setup_goes_back_to_qa_with_the_output_and_never_costs_the_dev_a_loop(build_line):
    seen = []

    def qa(call):
        seen.append(call.inputs)
        if "setup_failure" in call.inputs:
            return {"scenarios": [GOOD], "setup_check": SETUP_OK}
        return {"scenarios": [LOST], "setup_check": SETUP_BROKEN}

    line = build_line({("dev", "implement"): [dev(SUB)], ("qa", "seal"): qa})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    flags = line.orch.ticket(key).flags
    assert flags["sealed"]["setup"] == "ok" and flags["verify"]["sealed"]["passed"] == 1
    assert "rework" not in flags
    assert len(seen) == 2 and "make_data" in seen[1]["setup_failure"]["output_tail"]
    assert [d["ok"] for d in details(line, "sealed_setup")] == [False, True]
    assert "make_data" not in json.dumps(dev_inputs(line, 1))  # still hidden from the Dev


def test_a_setup_that_stays_broken_is_not_held_against_the_dev_and_the_report_says_so(build_line):
    broken = {"scenarios": [LOST], "setup_check": SETUP_BROKEN}
    line = build_line({("dev", "implement"): [dev(SUB)], ("qa", "seal"): lambda call: broken})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    assert line.orch.ticket(key).flags["sealed"]["status"] == "unusable"
    report = (line.f.path(line.f.spec.paths.runs) / key / "report.md").read_text()
    assert "hidden acceptance tests | **not run: their own setup fails" in report


def test_scenarios_without_a_setup_check_still_run_and_say_it_was_not_checked(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)], ("qa", "seal"): lambda call: {"scenarios": [GOOD]}})
    key = drive_to_implement(line)
    assert line.orch.ticket(key).flags["sealed"]["setup"] == "not-checked"
    report = (line.f.path(line.f.spec.paths.runs) / key / "report.md").read_text()
    assert "hidden acceptance tests | pass: 1 of 1" in report


# ------------------------------------------------------------------ what the Dev sees on a rework


def test_on_a_rework_the_dev_gets_its_own_new_files_and_diff(build_line):
    bad = dev("\n\ndef sub(a, b):\n    return a + b\n")
    swap = {"find": "def sub(a, b):\n    return a + b", "content": "def sub(a, b):\n    return a - b"}
    edits = [{"path": "calc/__init__.py", "action": "replace", **swap}]
    fix = {"edits": edits, "tests_added": [], "summary": "x", "self_review": "x"}
    line = build_line({("dev", "implement"): [bad, fix]})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    first, second = dev_inputs(line, 1), dev_inputs(line, 2)
    assert "your_diff" not in first and "tests/test_sub.py" not in first["files"]
    assert "tests/test_sub.py" in second["files"]  # the file it created: not in the plan, not in the index
    assert "+def sub(a, b):" in second["your_diff"]


def test_flags_written_by_one_helper_survive_another_holding_an_older_copy(line):
    key = line.ticket()
    line.tick()
    old = line.orch.ticket(key)
    line.orch.set_flags(old, profile_base="abc")
    line.orch.set_flags(old, installed=True)  # `old` never saw profile_base
    assert line.orch.ticket(key).flags["profile_base"] == "abc"


# ------------------------------------------------------------------ nothing is cut in silence


def _plan(*files: str) -> Plan:
    return Plan.model_validate(
        {"subtasks": [{"id": "S1", "title": "t", "owner": "dev", "files": list(files)}], "size": "S"}
    )


def test_a_long_file_is_listed_as_partial_and_shown_whole_when_asked(tmp_path):
    (tmp_path / "big.py").write_text("x = 1\n" * 5000)
    (tmp_path / "small.py").write_text("y = 1\n")
    ctx = context_files(tmp_path, _plan("big.py", "small.py"), "")
    assert len(ctx.files["big.py"]) <= MAX_FILE_CHARS and ctx.files["big.py"].endswith("\n")
    assert list(ctx.partial) == ["big.py"] and "30,000" in ctx.partial["big.py"]
    whole = context_files(tmp_path, _plan("big.py"), "", full=["big.py"])
    assert whole.files["big.py"] == "x = 1\n" * 5000 and not whole.partial


def test_files_that_did_not_fit_are_named(tmp_path):
    names = [f"f{i}.py" for i in range(8)]
    for n in names:
        (tmp_path / n).write_text("z = 1\n" * 1900)
    ctx = context_files(tmp_path, _plan(*names), "")
    assert set(ctx.files) | set(ctx.partial) == set(names) and any("no room" in v for v in ctx.partial.values())


def test_only_a_whole_file_write_over_something_unseen_is_refused(tmp_path):
    for n in ("seen.py", "cut.py", "never.py"):
        (tmp_path / n).write_text("a\n")
    ctx = Context("", {"seen.py": "a\n", "cut.py": "a"}, {"cut.py": "cut"})

    def edit(path, action="write"):
        return Edit(path=path, action=action, content="b", find="a")

    assert unseen_rewrites(tmp_path, [edit("seen.py"), edit("new.py"), edit("cut.py", "append")], ctx) == []
    assert unseen_rewrites(tmp_path, [edit("cut.py"), edit("./never.py")], ctx) == ["cut.py", "never.py"]


def test_a_refused_rewrite_shows_the_dev_the_whole_file_next_time(build_line):
    rewrite = dev(SUB)
    rewrite["edits"].append({"path": "server.py", "action": "write", "content": "print('short')\n"})
    line = build_line({("dev", "implement"): [rewrite, dev(SUB)]})
    key = drive_to_implement(line)
    for _ in range(3):
        line.tick()
    assert line.state(key) == "awaiting-review"
    assert "not shown the whole file" in details(line, "edit_rejected")[0]["error"]
    assert "HTTPServer" in dev_inputs(line, 2)["files"]["server.py"]


def test_split_diff_loses_nothing_and_names_the_file_in_every_part():
    def section(name: str, lines: int) -> str:
        head = f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -0,0 +1,{lines} @@\n"
        return head + "".join(f"+{name} line {i}\n" for i in range(lines))

    diff = section("a.py", 50) + section("huge.py", 6000) + section("z.py", 50)
    parts = split_diff(diff)
    assert len(parts) > 3 and all(len(p) <= MAX_DIFF_CHARS for p in parts)
    text = "".join(parts)
    assert all(f"+huge.py line {i}\n" in text for i in range(6000)) and "+z.py line 49\n" in text
    assert all("diff --git a/" in p for p in parts)
    assert split_diff("short") == ["short"] and split_diff("") == [""]


def test_security_reads_every_part_of_a_long_diff(build_line):
    change = dev(SUB)
    change["edits"].append({"path": "data/big.txt", "action": "write", "content": "row of data\n" * 6000})
    parts = []

    def security(call):
        parts.append(call.inputs.get("part"))
        low = {"severity": "low", "file": "data/big.txt", "issue": f"part {len(parts)}", "fix": ""}
        return {"verdict": "pass", "findings": [low]}

    line = build_line({("dev", "implement"): [change], ("security", "verify"): security})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review" and len(parts) >= 3 and parts[0] == f"1 of {len(parts)}"
    assert len(line.orch.ticket(key).flags["verify"]["security"]["findings"]) == len(parts)


# ------------------------------------------------------------------ errors: wait longer, then ask a person


def break_clarify(line, error: Exception):
    calls = []

    def boom(call):
        calls.append(1)
        raise error

    line.harness.script[("pm", "clarify")] = boom
    return calls


def test_a_step_that_keeps_failing_waits_longer_each_time_then_is_held_with_the_reason(line):
    calls = break_clarify(line, RuntimeError("model said no"))
    key = line.ticket()
    for _ in range(60):  # an hour of ticks a minute apart
        line.tick()
        line.clock.advance(1 / 60)
    assert len(calls) == retry.MAX_TRIES
    error = line.orch.ticket(key).flags["error"]
    assert error["held"] and error["message"] == "RuntimeError: model said no" and error["count"] == retry.MAX_TRIES
    assert any("needs a person" in str(n) for n in line.notes)

    line.harness.script.pop(("pm", "clarify"))
    line.orch.resume(key)
    line.tick()
    assert line.state(key) == "awaiting-creator" and "error" not in line.orch.ticket(key).flags


@pytest.mark.parametrize("error", [RealCallsDisabled("no key"), httpx.ConnectError("offline")])
def test_no_key_and_no_network_never_hold_a_ticket(line, error):
    calls = break_clarify(line, error)
    key = line.ticket()
    for _ in range(120):
        line.tick()
        line.clock.advance(1 / 60)
    flags = line.orch.ticket(key).flags
    assert not flags["error"]["held"] and 20 <= len(calls) <= 40  # about every five minutes
    line.harness.script.pop(("pm", "clarify"))
    line.clock.advance(1)
    line.tick()
    assert line.state(key) == "awaiting-creator"


@pytest.mark.parametrize("error", [httpx.ConnectError("https://jira.example/secret"), ConnectionError("down")])
def test_a_tracker_that_is_down_does_not_end_the_runner(line, error):
    key = line.ticket()
    line.tick()
    assert line.state(key) == "awaiting-creator"
    search = line.tracker.search_assigned

    def down(*a):
        raise error

    line.tracker.search_assigned = down
    line.say(key, "1. yes\n2. yes\n3. yes\n4. yes\n5. yes")
    for _ in range(3):
        line.tick()
    assert line.state(key) == "awaiting-approval"  # work already on the line goes on
    assert len(details(line, "tracker_unavailable")) == 1 and "secret" not in str(details(line, "tracker_unavailable"))
    line.tracker.search_assigned = search
    other = line.ticket(title="Another one")
    line.tick()
    assert line.state(other) == "awaiting-creator"


def test_switching_a_key_on_wakes_tickets_that_waited_for_one(line, monkeypatch):
    break_clarify(line, RealCallsDisabled("no key"))
    key = line.ticket()
    for _ in range(3):
        line.tick()
        line.clock.advance(1 / 30)
    assert line.orch.ticket(key).flags["error"]["kind"] == "model-access"
    db.set_control(line.con, "byo_hint_anthropic", "abcd")
    credentials.set_enabled(line.con, True, "anthropic")
    assert "error" not in line.orch.ticket(key).flags


def test_the_error_shown_to_people_never_carries_a_secret():
    key = "sk-ant-" + "api03-" + "A" * 40
    out = retry.after(None, "clarify", RuntimeError(f"bad header {key}"), 0)
    assert key not in out["message"]


# ------------------------------------------------------------------ testing a key


@pytest.fixture
def stored(monkeypatch):
    monkeypatch.setattr(credentials, "read_key", lambda p: "sk-ant-" + "x" * 30)


def client(status: int, body: dict) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body)))


def test_key_test_says_works_refused_or_missing_a_model(stored):
    listed = {"data": [{"id": "claude-opus-5-5"}]}
    assert credentials.test_key("anthropic", ["claude-opus-5-5"], client(200, listed))["ok"]
    missing = credentials.test_key("anthropic", ["claude-opus-5-5", "claude-x"], client(200, listed))
    assert not missing["ok"] and "claude-x" in missing["detail"]
    assert "refused" in credentials.test_key("anthropic", [], client(401, {}))["detail"]
    gem = {"models": [{"name": "models/gemini-a"}]}
    assert credentials.test_key("gemini", ["gemini-a"], client(200, gem))["ok"]


def test_the_claude_harness_loads_no_host_tools_or_settings(monkeypatch, factory_root):
    import claude_agent_sdk

    from swfactory.harness import _build
    from swfactory.harness.base import AgentCall
    from swfactory.schemas import SCHEMAS

    f, seen = load_factory(factory_root), {}

    async def fake_query(prompt, options):
        seen["options"] = options
        raise claude_agent_sdk.ResultError("no", data={"api_error_status": 401, "result": "Invalid API key"})
        yield

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)
    h = _build(f, "sdk", allow=True, key="sk-ant-x")
    pm = f.agents["pm"]
    call = AgentCall(ticket="T-1", role="pm", stage="spec", attempt=1, inputs={}, schema=SCHEMAS[pm.outputs["spec"]])
    with pytest.raises(RealCallsDisabled, match="check the key in Settings"):
        h.run(call, pm, f.model_for("pm"), "x")
    o = seen["options"]
    assert o.tools == [] and o.setting_sources == [] and o.strict_mcp_config


def test_the_console_lists_a_held_ticket_as_waiting_on_a_person(factory_root):
    from conftest import Line

    from swfactory.console.app import create_app

    line = Line(factory_root)
    break_clarify(line, RuntimeError("boom"))
    key = line.ticket()
    for _ in range(60):
        line.tick()
        line.clock.advance(1 / 60)
    con = db.connect(line.f.path(line.f.spec.paths.state_db))
    line.con.backup(con)  # the test line keeps its state in memory; the console reads the file
    con.close()
    app = TestClient(create_app(factory_root))
    row = next(t for t in app.get("/api/tickets").json() if t["key"] == key)
    assert row["held"] and row["human"] and key in app.get("/api/state").json()["waiting"]
