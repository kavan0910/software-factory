"""The execution part with nothing of the factory installed."""

from __future__ import annotations

import sys

import pytest
from swf_execution import cli, make
from swf_records import write
from swf_records.plans import plan_from
from swf_records.testing import ExecutionContract, PlanningContract


class TestOurs(ExecutionContract):
    def make(self):
        return make()

    def test_the_agent_gets_what_was_approved_and_what_failed(self):
        failed = [{"check": "x", "output_tail": "y"}]
        self.make().build(self.ask, self.job(evidence=failed, so_far="diff", chore={"name": "bump"}))
        assert self.told["spec"]["summary"] == PlanningContract.SPEC.summary
        assert [s["id"] for s in self.told["subtasks"]] == ["S1"] and self.told["failing_evidence"] == failed
        assert self.told["your_diff"] == "diff" and self.told["recipe"] == {"name": "bump"}
        self.make().build(self.ask, self.job())
        assert not {"failing_evidence", "your_diff", "partial_files", "recipe"} & set(self.told)


@pytest.fixture
def plan(tmp_path):
    p = plan_from("S-1", "api", "Refund an invoice", PlanningContract.SPEC, PlanningContract.STEPS)

    def save(status):
        write(tmp_path / "plan.json", p.model_copy(update={"status": status}))
        return str(tmp_path / "plan.json")

    return save


def test_the_brief_says_what_a_person_approved(plan, capsys):
    assert cli.main(["brief", plan("approved")]) == 0
    out = capsys.readouterr().out
    for part in ("Refund an invoice", "it is refused", "another person's invoice", "api/refund.py", "stop and say so"):
        assert part in out


def test_the_agent_is_asked_again_with_what_failed(plan, tmp_path, capsys):
    (tmp_path / "agent.py").write_text(
        "import pathlib, sys\nlog = pathlib.Path('log'); n = log.read_text().count('# Build') if log.exists() else 0\n"
        "log.open('a').write(sys.stdin.read()); pathlib.Path('out').write_text(str(n))\n"
    )
    (tmp_path / "check.py").write_text(
        "import pathlib, sys\nn = pathlib.Path('out').read_text()\n"
        "print('try', n, 'is not enough')\nsys.exit(n != '1')\n"
    )
    agent, check = f"{sys.executable} agent.py", f"{sys.executable} check.py"
    args = ["build", plan("approved"), "--tree", str(tmp_path), "--agent", agent]
    assert cli.main([*args, "--check", check]) == 0
    log = (tmp_path / "log").read_text()
    assert log.count("# Build this") == 2 and log.count("What failed the last time") == 1 and "try 0 is not" in log
    (tmp_path / "log").unlink()
    assert cli.main([*args, "--check", check, "--tries", "1"]) == 1  # it stops, and says so
    assert "still fails after 1 tries" in capsys.readouterr().err
    assert cli.main(args) == 3  # nothing checked it
    assert cli.main([*args, "--check", f"{sys.executable} -c 'raise SystemExit(2)'"]) == 3


def test_an_agent_cannot_approve_its_own_exception(plan, tmp_path, capsys):
    path = plan("approved")
    before = (tmp_path / "plan.json").read_bytes()
    (tmp_path / "agent.py").write_text(
        "import json, pathlib\np = pathlib.Path('plan.json'); d = json.loads(p.read_text())\n"
        "d['touches_sensitive'] = True; p.write_text(json.dumps(d)); pathlib.Path('auth.py').write_text('KEY = 2')\n"
    )
    check = f"{sys.executable} -c \"open('checked', 'w')\""
    args = ["build", path, "--tree", str(tmp_path), "--agent", f"{sys.executable} agent.py", "--check", check]
    assert cli.main(args) == 2 and "which a person approved" in capsys.readouterr().err
    assert (tmp_path / "plan.json").read_bytes() == before and not (tmp_path / "checked").exists()


def test_a_draft_is_not_built(plan, tmp_path, capsys):
    ran = tmp_path / "ran"
    agent = f"{sys.executable} -c \"open({str(ran)!r}, 'w')\""
    assert cli.main(["build", plan("draft"), "--agent", agent]) == 2
    assert not ran.exists() and "a person approves it first" in capsys.readouterr().err
