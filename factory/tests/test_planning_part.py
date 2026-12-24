"""The planning part as the factory uses it: ours, another one, none, and a plan somebody brings."""

from __future__ import annotations

import sys

import pytest
import yaml
from conftest import Line
from standin_planning import Desk
from swf_records import read, write
from swf_records.plans import plan_from
from swf_records.testing import PlanningContract
from test_cli import run

from swfactory import parts, planning_part, records
from swfactory.config import FactoryConfigError, load_factory

SPEC, STEPS = PlanningContract.SPEC, PlanningContract.STEPS.model_copy(update={"breaks": [], "decisions": []})
REPO = "pilot-tasktracker"


class TestStandIn(PlanningContract):
    def make(self):
        return Desk()


def use(root, name):
    p = root / "factory.yaml"
    d = yaml.safe_load(p.read_text())
    d["subsystems"]["planning"] = name
    p.write_text(yaml.safe_dump(d, sort_keys=False))


def mine(repo=REPO, spec=SPEC, steps=STEPS):
    return plan_from("ANY-1", repo, "My plan", spec, steps)


def why(line, key):
    return line.con.execute("SELECT why FROM transitions WHERE ticket = ? ORDER BY id DESC", (key,)).fetchone()["why"]


def to_plan(line, key):
    line.tick()
    line.say(key, "1. yes\n2. yes\n3. yes\n4. yes\n5. yes")
    line.tick()
    line.say(key, "/approve")
    line.tick()


def test_another_part_plans_in_its_place(factory_root):
    use(factory_root, "standin_planning:make")
    line = Line(factory_root)
    key = line.ticket()
    to_plan(line, key)
    assert line.state(key) == "awaiting-plan-approval" and line.orch.planning.asked == ["clarify", "spec", "plan"]


def test_what_a_part_says_of_its_own_plan_opens_no_gate(factory_root):
    use(factory_root, "standin_planning:boastful")
    steps = STEPS.model_dump() | {"touches_sensitive": True}
    steps["subtasks"][0]["files"] = ["calc/secret.py"]
    line = Line(factory_root, {("lead", "plan"): [steps]})
    key = line.ticket()
    to_plan(line, key)
    assert line.state(key) == "awaiting-plan-approval" and records.plan(line.con, key).status == "draft"
    assert '"touches_sensitive":true' in line.orch.ticket(key).plan_json  # the repo's own list says so


@pytest.mark.parametrize("name", ["nonsense", "no_such_package:make", "standin_planning:nope"])
def test_a_part_that_cannot_be_loaded_stops_the_factory(factory_root, name):
    use(factory_root, name)
    with pytest.raises(FactoryConfigError, match="subsystems.planning"):
        load_factory(factory_root)


def test_a_part_with_something_missing_stops_the_line(factory_root):
    use(factory_root, "standin_planning:unfinished")
    with pytest.raises(parts.BadPart):
        Line(factory_root)


def test_with_no_part_a_ticket_waits_for_a_plan_and_then_goes_the_usual_way(factory_root):
    use(factory_root, "off")
    line = Line(factory_root)
    key = line.ticket()
    line.tick()
    assert line.state(key) == "escalated" and "factory plan" in line.bot_comments(key)[-1]
    assert not line.harness.calls
    assert planning_part.give(line.orch, key, mine(), "ann") == "clarify"
    line.tick()
    assert line.state(key) == "awaiting-approval" and SPEC.summary in line.bot_comments(key)[-1]
    line.say(key, "/approve")
    line.tick()
    assert line.state(key) == "awaiting-plan-approval" and "Add the route" in line.bot_comments(key)[-1]
    # a person wants something else: nobody here can write it, so its author has to
    line.say(key, "Do it in two steps")
    line.tick()
    assert line.state(key) == "escalated" and "Do it in two steps" in line.bot_comments(key)[-1]
    two = STEPS.model_dump()
    two["subtasks"].append({**two["subtasks"][0], "id": "S2", "title": "Show it"})
    assert planning_part.give(line.orch, key, mine(steps=two), "ann") == "plan"  # the criteria are approved already
    line.tick()
    assert "Show it" in line.bot_comments(key)[-1] and not line.harness.calls
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "implement"


def test_a_plan_can_be_brought_to_a_factory_that_writes_its_own(line):
    key = line.ticket()
    line.tick()
    assert line.state(key) == "awaiting-creator"
    assert planning_part.give(line.orch, key, mine(), "ann") == "clarify"
    line.tick()
    assert line.state(key) == "awaiting-approval" and SPEC.summary in line.bot_comments(key)[-1]
    asked = len(line.harness.calls)
    line.say(key, "Say who may do it")  # and here the part revises it
    line.tick()
    assert line.state(key) == "awaiting-approval" and len(line.harness.calls) == asked + 1
    [call] = line.harness.calls[asked:]
    assert call.inputs["previous_spec"]["summary"] == SPEC.summary and call.inputs["feedback"] == "Say who may do it"
    assert "given_plan" not in line.orch.ticket(key).flags


def test_a_plan_that_is_brought_is_held_to_the_same_rules(line):
    key = line.ticket()
    to_plan(line, key)
    assert line.state(key) == "awaiting-plan-approval"
    long = SPEC.model_dump() | {"out_of_scope": ["a"], "criteria": [SPEC.criteria[0].model_dump()] * 8}
    long["assumptions"] = ["x"] * 5
    for plan, said in (
        (mine(), "only the steps may change"),
        (mine(repo="other"), "is about pilot-tasktracker"),
        (mine(steps={**STEPS.model_dump(), "size": None}), "size: Field required"),
        (mine(steps={**STEPS.model_dump(), "subtasks": []}), "subtasks"),
        (mine(spec=long), "over 15 lines"),
    ):
        with pytest.raises(planning_part.PlanRefused, match=said):
            planning_part.give(line.orch, key, plan, "ann")
    line.say(key, "/approve-plan")
    line.tick()
    with pytest.raises(planning_part.PlanRefused, match="until the work starts"):
        planning_part.give(line.orch, key, mine(), "ann")


def test_the_command_reads_a_plan_and_says_what_is_wrong(factory_root, tmp_path, capsys):
    run(factory_root, "tracker", "create", "--title", "Filter tasks", "--reporter", "alice", "--assign")
    run(factory_root, "tick")
    capsys.readouterr()
    write(tmp_path / "plan.json", mine())
    code, out = run(factory_root, "plan", "FACT-1", str(tmp_path / "plan.json"), "--by", "ann", capsys=capsys)
    assert code == 0 and "FACT-1 has this plan" in out
    assert read(tmp_path / "plan.json").status == "draft"
    (tmp_path / "bad.json").write_text("{}")
    assert run(factory_root, "plan", "FACT-1", str(tmp_path / "bad.json"))[0] == 1
    assert "a record says its format" in capsys.readouterr().err


def test_ours_needs_its_package(factory_root, monkeypatch):
    monkeypatch.setitem(sys.modules, "swf_planning", None)
    monkeypatch.setattr(parts.importlib.util, "find_spec", lambda name: None)
    assert "swf-planning is not installed" in parts.problem("planning", "builtin")
