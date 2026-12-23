"""The seams the subsystems plug into (extras.py): more context for an agent, plans only a person may approve, and more
checks during verify. The rule that matters: no automatic approval gets past a hold."""

import pytest
from test_build import SUB, dev, drive_to_implement

from swfactory import extras, trust
from swfactory.extras import Check

WHY = "the plan builds on a temporary design"


@pytest.fixture(autouse=True)
def only_mine(monkeypatch):
    for name in ("CONTEXT", "PLAN_HOLDS", "CHECKS"):
        monkeypatch.setattr(extras, name, [])


def to_plan(line) -> str:
    key = line.ticket()
    line.tick()
    line.say(key, "\n".join(f"{i}. yes" for i in range(1, 6)))
    line.tick()
    line.say(key, "/approve")
    line.tick()
    return key


def test_context_reaches_the_agent_and_a_broken_provider_does_not_stop_it(line):
    def map_(o, t, role, stage, inputs):
        return {"system_map": ["calc"]} if role == "tpm" else {}

    def broken(*a):
        raise ValueError("no map")

    extras.CONTEXT[:] = [broken, map_]
    line.ticket()
    line.tick()
    seen = {c.role: c.inputs for c in line.harness.calls}
    assert seen["tpm"]["system_map"] == ["calc"] and "system_map" not in seen["pm"]
    assert line.events("context_error")


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_earned_trust_does_not_approve_a_held_plan(line, level):
    extras.PLAN_HOLDS[:] = [lambda o, t, plan: [WHY]]
    trust.set_level(line.con, "alice", "pilot-tasktracker", level, "test", line.clock(), line.f.spec.trust)
    key = to_plan(line)
    assert line.state(key) == "awaiting-plan-approval"
    note = line.bot_comments(key)[-1]
    assert WHY in note and "work starts" not in note.lower()
    line.clock.advance(3)  # past the L1 veto window
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "implement"


def test_a_preapproved_lane_waits_for_a_person_too(line):
    extras.PLAN_HOLDS[:] = [lambda o, t, plan: [WHY]]
    key = line.ticket()
    line.tick()
    line.orch.set_flags(line.orch.ticket(key), preapproved="the chore lane")
    line.say(key, "\n".join(f"{i}. yes" for i in range(1, 6)))
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "implement"


def test_a_hold_that_cannot_be_checked_is_a_hold(line):
    def broken(*a):
        raise RuntimeError("db gone")

    extras.PLAN_HOLDS[:] = [broken]
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L2", "test", line.clock(), line.f.spec.trust)
    key = to_plan(line)
    assert line.state(key) == "awaiting-plan-approval" and line.events("plan_hold_error")


def test_a_failing_check_goes_back_to_the_dev_and_a_passing_one_is_reported(build_line):
    results = [
        Check("impact", "fail", "1 caller breaks", evidence=[{"check": "impact", "output_tail": "web calls /sub"}]),
        Check("impact", "pass", "no caller breaks"),
    ]
    extras.CHECKS[:] = [lambda o, t, ctx: results[min(ctx.loop, 1)]]
    line = build_line({("dev", "implement"): [dev(SUB), {**dev(""), "edits": dev(SUB)["edits"][1:]}]})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    second = [c for c in line.harness.calls if c.role == "dev"][1]
    assert second.inputs["failing_evidence"][0]["output_tail"] == "web calls /sub"
    [pr] = line.githost.prs.values()
    assert "| impact | pass: no caller breaks |" in pr["body"]


def test_a_check_that_breaks_is_reported_as_not_checked(build_line):
    def impact(*a):
        raise RuntimeError("boom")

    extras.CHECKS[:] = [impact]
    line = build_line({("dev", "implement"): [dev(SUB)]})
    drive_to_implement(line)
    [pr] = line.githost.prs.values()
    assert "| impact | not checked: it could not run |" in pr["body"] and line.events("check_error")


def test_a_hold_waits_for_a_person_once(build_line):
    found = Check("impact", "advice", "a caller elsewhere", hold="A caller elsewhere breaks.")
    extras.CHECKS[:] = [lambda o, t, ctx: found]
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive_to_implement(line)
    assert line.state(key) == "escalated"
    assert any("A caller elsewhere breaks." in c for c in line.bot_comments(key))
    line.orch.resume(key, here=True)
    line.tick()
    assert line.state(key) == "awaiting-review"  # decided: the same finding does not stop it again
