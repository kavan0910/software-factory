"""Phase 2 end to end on a fixture repo: implement → verify (→ rework) → report → PR → review, with a local runner,
a real git origin (a bare repo) and a fake Git host. The plan's Phase 2 "done when": a feature ticket reaches a
reviewable PR with a full report and green checks, with no human help after /approve.
"""

import json
import subprocess
from pathlib import Path

import pytest

from swfactory import verify as V
from swfactory.build import context_files
from swfactory.schemas import Edit, Plan
from swfactory.workspace import Workspace, WorkspaceError

TITLE = "Add a subtract helper"
DESC = "We need sub(a, b) next to add(a, b) in the calc module."
ANSWER_ALL = "\n".join(f"{i}. yes" for i in range(1, 6))
SUB = "\n\ndef sub(a, b):\n    return a - b\n"
BAD_SUB = "\n\ndef sub(a, b):\n    return a + b\n"
TEST_SUB = (
    "import unittest\n\nfrom calc import sub\n\n\nclass SubTest(unittest.TestCase):\n"
    "    def test_sub(self):\n        self.assertEqual(sub(5, 3), 2)\n"
)


def dev(code: str) -> dict:
    return {
        "edits": [
            {"path": "calc/__init__.py", "action": "append", "content": code},
            {"path": "tests/test_sub.py", "action": "write", "content": TEST_SUB},
        ],
        "tests_added": ["tests/test_sub.py"],
        "summary": "Add sub(a, b) with a unit test.",
        "self_review": "Plain function, matches add(); test covers the criterion.",
    }


def drive_to_implement(line) -> str:
    key = line.ticket(title=TITLE, desc=DESC)
    line.tick()
    line.say(key, ANSWER_ALL)
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    line.tick()
    return key


def remote_branches(origin: Path) -> list[str]:
    out = subprocess.run(["git", "ls-remote", "--heads", str(origin)], capture_output=True, text=True).stdout
    return [ln.split("refs/heads/")[1] for ln in out.splitlines()]


def test_phase2_done_when_ticket_to_reviewable_pr(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    states = [b for _, b in line.transitions(key)]
    assert states[-5:] == ["implement", "verify", "report", "pr", "awaiting-review"]

    # the branch was pushed to the real origin with the change committed
    assert "factory/fact-1" in remote_branches(line.origin)
    # the PR carries the Lead's report: criteria, checks, per-agent cost table
    [pr] = line.githost.prs.values()
    assert pr["title"] == f"[{key}] {TITLE}" and not pr["draft"]
    for part in ("### Acceptance criteria", "### Checks", "| test:unit | pass |", "### Agents", "| dev |", "**total**"):
        assert part in pr["body"], part
    # the ticket got the PR link and the 3-line summary
    last = line.bot_comments(key)[-1]
    assert pr["url"] in last and len(last.splitlines()) == 4
    assert line.tracker.get_issue(key).status == "In Review"
    # report files and the verify record
    runs = line.f.path("runs.nosync") / key
    report = json.loads((runs / "report.json").read_text())
    assert report["rework_loops"] == 0 and all(c["status"] == "pass" for c in report["criteria"])
    assert (runs / "report.md").exists() and (runs / "verify-1.json").exists()

    # the run was scored at the PR, with no scorer failing to run
    assert not line.events("score_error"), line.events("score_error")
    scored = {r[0] for r in line.con.execute("SELECT scorer FROM scores WHERE ticket = ?", (key,))}
    assert {"stage_compliance", "verbosity", "spec_coverage"} <= scored, scored

    # a person merges: the factory sees it (it never merges itself)
    pr["state"] = "MERGED"
    line.tick()
    assert line.state(key) == "monitor" and "merged" in [b for _, b in line.transitions(key)]
    assert not line.events("score_error") and not line.events("retro_error"), line.events("retro_error")
    assert line.events("retro")


FIX_SUB = {
    "edits": [
        {
            "path": "calc/__init__.py",
            "action": "replace",
            "find": "def sub(a, b):\n    return a + b",
            "content": "def sub(a, b):\n    return a - b",
        }
    ],
    "summary": "Fix sub().",
}


def test_failing_check_goes_back_to_dev_with_only_the_evidence(build_line):
    line = build_line({("dev", "implement"): [dev(BAD_SUB), FIX_SUB]})  # first attempt is wrong, second fixes it
    key = drive_to_implement(line)
    line.tick()  # a tick advances a ticket at most 8 steps; the rework path needs one more
    assert line.state(key) == "awaiting-review"
    dev_calls = [c for c in line.harness.calls if c.role == "dev"]
    assert len(dev_calls) == 2
    evidence = dev_calls[1].inputs["failing_evidence"]
    assert evidence and evidence[0]["check"] == "test:unit" and "FAIL" in evidence[0]["output_tail"]
    assert "spec" in dev_calls[1].inputs and "suites" not in dev_calls[1].inputs  # evidence only, not whole reports
    assert line.orch.ticket(key).flags["rework"] == 1


def test_rework_limit_opens_a_draft_pr_and_escalates(build_line):
    line = build_line({("dev", "implement"): lambda call: dev(BAD_SUB) if call.attempt == 1 else {"edits": []}})
    key = drive_to_implement(line)
    for _ in range(4):
        line.tick()
    assert line.state(key) == "escalated"
    [pr] = line.githost.prs.values()
    assert pr["draft"] and "**Draft:**" in pr["body"]
    assert "Draft pull request" in line.bot_comments(key)[-1]
    assert line.orch.ticket(key).flags["rework"] == 3 and line.notes


def test_edit_to_a_sensitive_path_goes_back_to_the_plan_and_a_person(build_line):
    """Seen on a real Gemini run: the plan missed a sensitive file, and the Dev retried it until escalation. Now the
    refusal sends the plan back to the Lead with the file, code flags it, and a person approves before it is edited."""
    bad = {"edits": [{"path": "calc/secret.py", "action": "write", "content": "TOKEN = 'x'\n"}]}
    line = build_line({("dev", "implement"): lambda call: bad})
    key = drive_to_implement(line)
    line.tick()
    assert line.events("edit_rejected")
    assert not (line.workspace.worktree(key) / "calc" / "secret.py").exists()  # nothing written
    assert line.state(key) == "awaiting-plan-approval"
    t = line.orch.ticket(key)
    assert json.loads(t.plan_json)["touches_sensitive"] and not t.flags.get("rework")  # no rework loop spent
    lead = [c for c in line.harness.calls if c.role == "lead" and c.stage == "plan"][-1]
    assert "calc/secret.py" in lead.inputs["feedback"] and lead.inputs["sensitive_paths"]
    line.say(key, "/approve-plan")
    line.tick()
    dev_in = [c for c in line.harness.calls if c.role == "dev"][-1].inputs
    assert dev_in["may_edit_sensitive"] and (line.workspace.worktree(key) / "calc" / "secret.py").exists()


def test_review_changes_go_back_to_implement_with_the_comments(build_line):
    line = build_line(
        {
            ("dev", "implement"): [
                dev(SUB),
                {"edits": [{"path": "calc/__init__.py", "action": "append", "content": "\n# reviewed\n"}]},
            ]
        }
    )
    key = drive_to_implement(line)
    pr = line.githost.prs[1]
    pr["review"], pr["comments"] = "CHANGES_REQUESTED", ["Please add a comment above sub()."]
    line.tick()
    dev_calls = [c for c in line.harness.calls if c.role == "dev"]
    assert dev_calls[-1].inputs["failing_evidence"] == [
        {"check": "review", "output_tail": "Please add a comment above sub()."}
    ]
    assert line.state(key) == "awaiting-review" and len(line.githost.prs) == 1  # same PR, updated


def test_no_change_is_never_shipped(build_line):
    line = build_line()  # the scripted model has no edits for this ticket
    key = drive_to_implement(line)
    for _ in range(3):
        line.tick()
    v = line.orch.ticket(key).flags["verify"]
    assert v["changed_files"] == [] and line.state(key) == "escalated"


def test_an_environment_failure_escalates_without_spending_dev_loops(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    line.f.spec.verify.perf = True
    line.orch.perf_vs_main = lambda t, path, profile: V.PerfResult(
        None, None, ok=False, infra=True, note="could not be measured on main"
    )
    key = drive_to_implement(line)
    assert line.state(key) == "escalated" and line.events("infra_error")
    assert len([c for c in line.harness.calls if c.role == "dev"]) == 1  # no rework loops for an infra problem
    assert line.orch.ticket(key).flags.get("rework", 0) == 0 and not line.githost.prs


# ---------------------------------------------------------------- units


def test_workspace_apply_guards(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\nx = 1\n")
    with pytest.raises(WorkspaceError, match="outside"):
        Workspace.apply(tmp_path, [Edit(path="../evil.py", action="write", content="")], [], False)
    with pytest.raises(WorkspaceError, match="outside"):
        Workspace.apply(tmp_path, [Edit(path=".git/config", action="write", content="")], [], False)
    with pytest.raises(WorkspaceError, match="exactly once"):
        Workspace.apply(tmp_path, [Edit(path="a.py", action="replace", find="x = 1", content="y")], [], False)
    with pytest.raises(WorkspaceError, match="sensitive"):
        Workspace.apply(tmp_path, [Edit(path="auth/k.py", action="write", content="")], ["auth/*"], False)
    assert Workspace.apply(tmp_path, [Edit(path="auth/k.py", action="write", content="")], ["auth/*"], True)


def test_context_files_use_the_plan_and_the_index(build_line):
    line = build_line()
    path = line.workspace.checkout("FACT-9", str(line.origin), "main")
    plan = Plan.model_validate(
        {"subtasks": [{"id": "S1", "title": "t", "owner": "dev", "files": [".factory/profile.yaml"]}], "size": "S"}
    )
    patterns, files, _ = context_files(path, plan, "add a subtract helper")
    assert "plain-functions" in patterns
    assert list(files) == [".factory/profile.yaml", "calc/__init__.py", "tests/test_calc.py"]


def test_perf_comparison():
    csv = "Type,Name,Request Count,95%\nGET,/a,10,12\n,Aggregated,10,40\n"
    assert V.p95_from_locust(csv) == 40.0
    assert V.compare_perf(43, 40).ok  # +7.5%
    assert V.compare_perf(45, 40).ok  # +12% but only 5 ms: below the noise floor
    assert V.compare_perf(97, 81).ok  # the rehearsal's flake: +20%, 16 ms
    worse = V.compare_perf(140, 100)
    assert not worse.ok and "+40%" in worse.note
    assert not V.compare_perf(None, 40).ok
