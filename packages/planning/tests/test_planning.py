"""The planning part with nothing of the factory installed."""

from __future__ import annotations

import json
import sys

import pytest
from swf_planning import cli, make
from swf_planning.review import problems
from swf_records import Plan, read, write
from swf_records.parts import NoAnswer
from swf_records.plans import plan_from, spec_of, steps_of
from swf_records.testing import PlanningContract


class TestOurs(PlanningContract):
    def make(self):
        return make()


def full() -> Plan:
    return plan_from("S-1", "api", "Refunds", PlanningContract.SPEC, PlanningContract.STEPS)


def test_a_record_loses_nothing_of_what_the_model_said():
    p = full()
    assert spec_of(p) == PlanningContract.SPEC and steps_of(p) == PlanningContract.STEPS
    step = {**p.subtasks[0].model_dump(), "x": 1}
    newer = Plan.model_validate({**p.model_dump(), "colour": "blue", "subtasks": [step]})
    assert steps_of(newer) == PlanningContract.STEPS  # what a newer writer adds is left alone


def test_a_plan_never_approves_itself():
    p = plan_from("S-1", "api", "Refunds", PlanningContract.SPEC, status="approved")
    assert p.status == "draft"


AGENT = """
import json, pathlib, sys
text = sys.stdin.read()
log = pathlib.Path(sys.argv[1]); log.write_text(log.read_text() + text + "\\n=====\\n" if log.exists() else text)
replies = json.loads(pathlib.Path(sys.argv[2]).read_text())
for name, reply in replies.items():
    if name in text.split("INPUTS")[0]:
        print("Here it is:\\n" + json.dumps(reply)); break
"""


@pytest.fixture
def agent(tmp_path):
    (tmp_path / "agent.py").write_text(AGENT.replace("\\\\n", "\\n"))
    q = {"text": "Which days count?", "predicted": "PREDICTED", "confidence": 0.5, "options": []}
    replies = {
        "Find what the request leaves open": {"questions": [q]},
        "technical product manager": {"work_type": "small feature", "size": "S"},
        "Write the spec": PlanningContract.SPEC.model_dump(),
        "Write the plan": PlanningContract.STEPS.model_dump(),
    }
    (tmp_path / "replies.json").write_text(json.dumps(replies))
    (tmp_path / "request.md").write_text("# Refund an invoice\n\nWithin thirty days.\n")
    return f"{sys.executable} {tmp_path / 'agent.py'} {tmp_path / 'log'} {tmp_path / 'replies.json'}"


def test_a_request_becomes_a_plan_with_any_agent(agent, tmp_path, capsys):
    ask = ["ask", str(tmp_path / "request.md"), "--agent", agent, "--tree", str(tmp_path)]
    assert cli.main(ask) == 0
    out = capsys.readouterr().out
    assert "1. Which days count?" in out and "size S" in out and "PREDICTED" not in out  # it would lead the answer
    (tmp_path / "answers.md").write_text("Working days")
    out = tmp_path / "plan.json"
    args = ["plan", str(tmp_path / "request.md"), "--agent", agent, "--tree", str(tmp_path), "-o", str(out)]
    assert cli.main([*args, "--answers", str(tmp_path / "answers.md")]) == 0
    p = read(out, "plan")
    assert p.title == "Refund an invoice" and p.status == "draft" and steps_of(p) == PlanningContract.STEPS
    assert "Working days" in (tmp_path / "log").read_text()
    assert cli.main(["check", str(out)]) == 0
    assert cli.main(["approve", str(out), "--by", "ann"]) == 0
    assert (read(out, "plan").status, read(out, "plan").approved_by) == ("approved", "ann")


def test_an_agent_that_answers_nonsense_is_asked_twice_and_no_more(tmp_path, capsys):
    (tmp_path / "request.md").write_text("Refund")
    (tmp_path / "a.py").write_text(f"open({str(tmp_path / 'n')!r}, 'a').write('x'); print('{{}}')")
    agent = f"{sys.executable} {tmp_path / 'a.py'}"
    args = ["plan", str(tmp_path / "request.md"), "--agent", agent, "--tree", str(tmp_path)]
    assert cli.main(args) == 2 and (tmp_path / "n").read_text() == "xx"
    assert "pm/spec can't be used: summary: Field required" in capsys.readouterr().err
    assert cli.main([*args[:3], "no-such-agent"]) == 2 and "no command called" in capsys.readouterr().err
    assert cli.main([*args[:3], ""]) == 2 and "name the agent" in capsys.readouterr().err


def test_what_is_wrong_with_a_plan_is_said(tmp_path, capsys):
    p = full()
    assert problems(p) == []
    p.subtasks[0].criteria, p.subtasks[0].files = [1, 7], ["../secrets"]
    p.subtasks.append(p.subtasks[0].model_copy(update={"files": [], "criteria": []}))
    p.size = None
    said = "\n".join(problems(p))
    for part in ("size: Field required", "criterion 2 has no step", "no criterion 7", "not a path", "two with this id"):
        assert part in said
    write(tmp_path / "p.json", p)
    assert cli.main(["approve", str(tmp_path / "p.json"), "--by", "ann"]) == 1
    assert read(tmp_path / "p.json", "plan").status == "draft" and capsys.readouterr().err
    assert cli.main(["check", str(tmp_path / "p.json")]) == 1 and "names no file" in capsys.readouterr().err


def test_no_answer_is_an_error_of_the_part():
    assert issubclass(NoAnswer, RuntimeError)


def test_tpm_questions_that_repeat_pm_are_dropped():
    from types import SimpleNamespace as Q

    from swf_planning.words import new_questions

    pm = [
        Q(text="Which task fields should be included in the CSV export?"),
        Q(text="Should archived tasks be included?"),
    ]
    tpm = [
        Q(text="Which specific task fields should be included in the CSV export?"),  # seen on a real Gemini run
        Q(text="Should completed or archived tasks be included by default?"),
        Q(text="How large can a project's task list get before streaming matters?"),
    ]
    assert [q.text for q in new_questions(pm, tpm)] == [tpm[2].text]
