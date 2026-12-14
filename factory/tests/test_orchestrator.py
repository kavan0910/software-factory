"""The orchestrator end to end on the local tracker, a fake model and a fake clock.

The first test is the plan's Phase 1 "done when": a ticket assigned to the bot gets clear questions, a human reply
produces the spec, and /approve moves it to plan; every step is recorded.
"""

import json

import pytest

from swfactory import brevity, trust
from swfactory.orchestrator import IllegalTransition

ANSWERS = "1. The list shrinks to matching tasks\n2. status and priority\n3. members of the project"


def run_to_awaiting_creator(line):
    key = line.ticket()
    line.tick()
    assert line.state(key) == "awaiting-creator"
    return key


# ---------------------------------------------------------------- Phase 1 "done when"


def test_phase1_done_when_ticket_to_plan(line):
    key = run_to_awaiting_creator(line)
    [questions] = line.bot_comments(key)
    assert questions.startswith("@alice ") and "1. " in questions
    preds = line.con.execute("SELECT * FROM predictions WHERE ticket = ?", (key,)).fetchall()
    assert 1 <= len(preds) <= 5
    for p in preds:  # sealed: hashed and timestamped before posting, never in the comment
        assert p["sealed_hash"] and p["sealed_at"] <= p["posted_at"]
        assert p["predicted"] not in questions
    sealed_file = line.f.path("runs.nosync") / key / "clarify" / "round-1.sealed.json"
    assert all("predicted" not in r for r in json.loads(sealed_file.read_text()))
    assert line.tracker.get_issue(key).status == "Awaiting creator"

    line.say(key, ANSWERS)
    line.tick()
    assert line.state(key) == "awaiting-approval"
    spec_comment = line.bot_comments(key)[-1]
    spec_lines = spec_comment.split("\n\nReply")[0].removeprefix("@alice ").splitlines()
    assert len(spec_lines) <= 15 and "Given " in spec_comment and "/approve" in spec_comment
    matched = line.con.execute("SELECT matched FROM predictions WHERE ticket = ? ORDER BY qno", (key,)).fetchall()
    assert [m[0] for m in matched] == [0, 1, 1]  # compared with the creator's real reply afterwards

    line.say(key, "/approve")
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"  # L0: the plan waits for a person
    assert "/approve-plan" in line.bot_comments(key)[-1]
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "implement"

    assert line.transitions(key) == [
        (None, "intake"),
        ("intake", "clarify"),
        ("clarify", "awaiting-creator"),
        ("awaiting-creator", "spec"),
        ("spec", "awaiting-approval"),
        ("awaiting-approval", "plan"),
        ("plan", "awaiting-plan-approval"),
        ("awaiting-plan-approval", "implement"),
    ]
    agents = [(r["agent"], r["stage"]) for r in line.con.execute("SELECT * FROM runs ORDER BY id")]
    assert agents == [("pm", "clarify"), ("tpm", "clarify"), ("pm", "spec"), ("lead", "plan")]
    assert all((line.f.path("runs.nosync") / key / a / "1").exists() for a in ("pm", "tpm", "lead"))


# ---------------------------------------------------------------- blueprint enforcement


def test_undeclared_transition_is_rejected_and_recorded(line):
    key = run_to_awaiting_creator(line)
    with pytest.raises(IllegalTransition):
        line.orch.transition(line.orch.ticket(key), "pr")
    assert line.events("illegal_transition")
    assert line.state(key) == "awaiting-creator"


def test_hold_stops_the_line_at_a_state(line):
    key = run_to_awaiting_creator(line)
    line.say(key, ANSWERS)
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    line.tick()
    line.tick()
    assert line.state(key) == "implement"  # the Line fixture holds at implement
    assert not line.events("agent_run") or all(
        r["agent"] != "dev" for r in line.con.execute("SELECT agent FROM runs").fetchall()
    )


# ---------------------------------------------------------------- clarification policy


def test_reminder_at_24h_blocked_at_72h_and_back_on_reply(line):
    key = run_to_awaiting_creator(line)
    line.clock.advance(23)
    line.tick()
    assert len(line.bot_comments(key)) == 1
    line.clock.advance(1.5)
    line.tick()
    line.tick()
    assert line.bot_comments(key)[-1].endswith("waiting on the questions above.")
    assert len(line.bot_comments(key)) == 2  # reminded once
    line.clock.advance(48)
    line.tick()
    assert line.state(key) == "blocked" and line.tracker.get_issue(key).status == "Blocked – needs info"
    assert line.notes and "blocked" in line.notes[0][0]
    line.say(key, ANSWERS)
    line.tick()
    assert line.state(key) == "awaiting-approval"  # unblocked, and the reply itself was used


TWO_QS = {
    "questions": [
        {"text": "Which fields can be filtered?", "predicted": "status", "confidence": 0.5},
        {"text": "Who can see the filter?", "predicted": "members", "confidence": 0.5},
    ]
}


def test_unanswered_questions_are_asked_again_then_escalated_after_3_rounds(make_line):
    line = make_line({("pm", "clarify"): lambda call: TWO_QS})  # the creator keeps leaving question 2 open
    key = run_to_awaiting_creator(line)
    for round_no in (1, 2):
        line.say(key, "1. The list shrinks")
        line.tick()
        assert line.state(key) == "awaiting-creator" and line.orch.ticket(key).round == round_no + 1
        assert "follow-up" in line.bot_comments(key)[-1]
    line.say(key, "1. The list shrinks")
    line.tick()
    assert line.state(key) == "escalated"
    assert line.orch.resume(key) == "clarify"


def test_any_reply_other_than_approve_revises_the_spec(line):
    key = run_to_awaiting_creator(line)
    line.say(key, ANSWERS)
    line.tick()
    line.say(key, "Please also keep the filter when the page reloads.")
    line.tick()
    assert line.state(key) == "awaiting-approval"
    assert "keep the filter when the page reloads" in line.bot_comments(key)[-1]
    assert line.orch.ticket(key).flags["spec_version"] == 2


def test_no_questions_override_goes_straight_to_a_spec_with_assumptions(line):
    key = run_to_awaiting_creator(line)
    line.say(key, "/no-questions")
    line.tick()
    assert line.state(key) == "awaiting-approval"
    assert "Assumptions (correct any that are wrong):" in line.bot_comments(key)[-1]


def test_oversized_ticket_is_rejected(line):
    key = line.ticket(title="Rewrite the entire app in Rust", desc="A complete redesign of the whole app.")
    line.tick()
    assert line.state(key) == "rejected"
    assert "too large" in line.bot_comments(key)[-1]


def test_a_question_that_leaks_its_prediction_is_never_posted(make_line):
    leaky = {
        "questions": [
            {
                "text": "Should the export be CSV with a header row?",
                "predicted": "CSV with a header row",
                "confidence": 0.8,
            },
            {"text": "Which columns should the export include?", "predicted": "title and status", "confidence": 0.5},
        ]
    }
    line = make_line({("pm", "clarify"): [leaky]})
    key = run_to_awaiting_creator(line)
    assert "CSV with a header row" not in line.bot_comments(key)[0]
    assert line.events("prediction_leak_dropped")


def test_leading_questions_are_flagged_and_options_shuffled(make_line):
    q = {
        "questions": [
            {
                "text": "Weekdays only, right?",
                "predicted": "yes",
                "confidence": 0.9,
                "options": ["Weekdays (recommended)", "Every day", "Weekends"],
            }
        ]
    }
    line = make_line({("pm", "clarify"): [q]})
    key = run_to_awaiting_creator(line)
    assert line.con.execute("SELECT leading FROM predictions").fetchone()[0] == 1
    assert "recommended" not in line.bot_comments(key)[0]


# ---------------------------------------------------------------- trust-gated plan approval


def approve_spec(line):
    key = run_to_awaiting_creator(line)
    line.say(key, ANSWERS)
    line.tick()
    line.say(key, "/approve")
    line.tick()
    return key


def test_plan_feedback_revises_the_plan_and_resets_the_streak(line):
    key = approve_spec(line)
    line.say(key, "Split the tests into their own step.")
    line.tick()
    assert line.state(key) == "awaiting-plan-approval" and line.orch.ticket(key).flags["plan_version"] == 2
    line.say(key, "/approve-plan")
    line.tick()
    row = line.con.execute("SELECT * FROM trust WHERE user = 'alice'").fetchone()
    assert line.state(key) == "implement" and row["streak"] == 0


def test_l1_auto_approves_after_the_veto_window(line):
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L1", "test", line.clock(), line.f.spec.trust)
    key = approve_spec(line)
    assert line.state(key) == "awaiting-plan-approval" and "Work starts in 2h" in line.bot_comments(key)[-1]
    line.clock.advance(1)
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"
    line.clock.advance(1.1)
    line.tick()
    assert line.state(key) == "implement"


def test_l1_still_waits_for_sensitive_or_large_plans(make_line):
    plan = {"subtasks": [{"id": "S1", "title": "Change login", "owner": "dev"}], "size": "L"}
    line = make_line({("lead", "plan"): [plan]})
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L1", "test", line.clock(), line.f.spec.trust)
    key = approve_spec(line)
    line.clock.advance(5)
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"


def test_pattern_break_forces_the_gate_even_at_l2(make_line):
    plan = {
        "subtasks": [{"id": "S1", "title": "x", "owner": "dev"}],
        "size": "S",
        "pattern_breaks": [
            {
                "pattern": "router-service-repo",
                "justification": "j",
                "expected_gain": "30% faster",
                "measured_by": "locust p95",
            }
        ],
    }
    line = make_line({("lead", "plan"): [plan]})
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L2", "test", line.clock(), line.f.spec.trust)
    key = approve_spec(line)
    assert line.state(key) == "awaiting-plan-approval" and "Pattern breaks" in line.bot_comments(key)[-1]


def test_l2_plan_is_informational(line):
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L2", "test", line.clock(), line.f.spec.trust)
    key = approve_spec(line)
    assert line.state(key) == "implement" and "For information" in line.bot_comments(key)[-1]


def test_sensitive_plan_demotes_one_level(make_line):
    plan = {"subtasks": [{"id": "S1", "title": "x", "owner": "dev"}], "size": "S", "touches_sensitive": True}
    line = make_line({("lead", "plan"): [plan]})
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L1", "test", line.clock(), line.f.spec.trust)
    approve_spec(line)
    assert line.con.execute("SELECT level FROM trust WHERE user = 'alice'").fetchone()[0] == "L0"


def test_trust_override_rules(line):
    t = line.f.spec.trust
    assert "L2 needs L1" in trust.override(line.con, "bob", "pilot-tasktracker", "L2", 0, t, by="bob")
    assert trust.override(line.con, "bob", "pilot-tasktracker", "L1", 0, t, by="bob") is None
    # graduation needs the pattern pass rate, which is scored from Phase 3: a streak alone is not enough
    for _ in range(6):
        trust.record_plan_outcome(
            line.con, "carol", "pilot-tasktracker", approved_without_edits=True, pattern_pass_rate=None, now=0, spec=t
        )
    assert line.con.execute("SELECT level FROM trust WHERE user = 'carol'").fetchone()[0] == "L0"
    trust.record_plan_outcome(
        line.con, "carol", "pilot-tasktracker", approved_without_edits=True, pattern_pass_rate=0.95, now=0, spec=t
    )  # and reviews must agree with the plans too (LRN-3): no review evidence yet, so still L0
    assert line.con.execute("SELECT level FROM trust WHERE user = 'carol'").fetchone()[0] == "L0"
    trust.record_plan_outcome(
        line.con,
        "carol",
        "pilot-tasktracker",
        approved_without_edits=True,
        pattern_pass_rate=0.95,
        review_pass_rate=0.9,
        now=0,
        spec=t,
    )
    assert line.con.execute("SELECT level FROM trust WHERE user = 'carol'").fetchone()[0] == "L1"


def test_trust_command_in_the_ticket(line):
    key = run_to_awaiting_creator(line)
    line.say(key, "/trust L1")
    line.tick()
    assert line.con.execute("SELECT level FROM trust WHERE user = 'alice'").fetchone()[0] == "L1"
    assert line.state(key) == "awaiting-creator"  # a bare command is not an answer


# ---------------------------------------------------------------- budget, crash-resume, control


def test_hard_budget_stops_the_ticket(make_line):
    from swfactory.harness.base import RawResult, Usage

    line = make_line()
    real_run = line.harness.run

    def expensive(call, agent, model, prompt):
        r = real_run(call, agent, model, prompt)
        return RawResult(r.output, Usage(model.id, cost_usd=31.0), r.transcript)

    line.harness.run = expensive
    key = line.ticket()
    line.tick()
    assert line.state(key) == "over-budget"
    assert "budget" in line.bot_comments(key)[-1] and line.notes


def test_crash_mid_handler_resumes_without_double_posting(line):
    key = line.ticket()
    real_add = line.tracker.add_comment
    boom = {"once": True}

    def flaky(*a, **kw):
        if boom.pop("once", False):
            raise ConnectionError("tracker down")
        return real_add(*a, **kw)

    line.tracker.add_comment = flaky
    line.tick()
    assert line.state(key) == "clarify" and line.events("handler_error")
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-creator" and len(line.bot_comments(key)) == 1


def test_pause_and_per_ticket_pause(line):
    from swfactory import db

    key = line.ticket()
    db.set_control(line.con, "paused", "1")
    assert line.tick() == {"paused": True}
    db.set_control(line.con, "paused", "0")
    line.tick()
    line.con.execute("UPDATE tickets SET paused = 1 WHERE key = ?", (key,))
    line.say(key, ANSWERS)
    line.tick()
    assert line.state(key) == "awaiting-creator"
    line.orch.resume(key)
    line.tick()
    assert line.state(key) == "awaiting-approval"


def test_only_one_question_comment_per_round_even_if_ticked_repeatedly(line):
    key = run_to_awaiting_creator(line)
    for _ in range(3):
        line.tick()
    assert len(line.bot_comments(key)) == 1


def test_strip_commands_keeps_the_answer():
    assert brevity.strip_commands("/trust L1") == ""
    assert brevity.strip_commands("/approve\nand keep it fast") == "and keep it fast"


def test_brevity_limits_hold_on_every_posted_comment(line):
    key = approve_spec(line)
    for body in line.bot_comments(key):
        for ln in body.splitlines():
            assert len(ln) <= 260
    assert not any(brevity.is_leading(c) for c in line.bot_comments(key))
