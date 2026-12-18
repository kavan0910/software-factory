"""A change across several repos: a mission whose children each change one repo of the project, with a PR per repo.

The TPM says the ticket spans the project's repos, the Lead names the repo of every child, and each child then runs the
ordinary single-repo pipeline on its own repo: its own worktree, branch, verification and PR. The parent is done only
when every child has landed.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pytest
import yaml
from conftest import Line, make_origin

from swfactory import missions as MS
from swfactory import projects
from swfactory.schemas import MissionPlan
from swfactory.workspace import branch_for

PARENT = ("Add sub to the API and mul to the web app", "The API gains sub; the web app then gains mul.")
CODE = {
    "sub": "\n\ndef sub(a, b):\n    return a - b\n",
    "mul": "\n\ndef mul(a, b):\n    return a * b\n",
}
PLAN = {
    "summary": "sub in the API, then mul in the web app",
    "milestones": [
        {"id": "M1", "title": "API", "goal": "the API has sub"},
        {"id": "M2", "title": "Web", "goal": "the web app has mul"},
    ],
    "children": [
        {"id": "C1", "title": "Add sub to calc", "milestone": "M1", "repo": "pilot-tasktracker"},
        {"id": "C2", "title": "Add mul to calc", "milestone": "M2", "repo": "web-app", "depends_on": ["C1"]},
    ],
}


@pytest.fixture
def two_repos(factory_root, tmp_path):
    """The factory's one repo plus a second, each with its own bare origin."""
    other = tmp_path / "second"
    other.mkdir()
    second = make_origin(other).rename(other / "web-app.git")  # a clone is named after its address: keep them apart
    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["repos"]["web-app"] = {"url": str(second), "default_branch": "main"}
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    return factory_root, second


def change(fn: str) -> dict:
    test = (
        f"import unittest\n\nfrom calc import {fn}\n\n\nclass T(unittest.TestCase):\n"
        f"    def test_{fn}(self):\n        self.assertTrue(callable({fn}))\n"
    )
    return {
        "edits": [
            {"path": "calc/__init__.py", "action": "append", "content": CODE[fn]},
            {"path": f"tests/test_{fn}.py", "action": "write", "content": test},
        ],
        "tests_added": [f"tests/test_{fn}.py"],
        "summary": f"Add {fn}.",
        "self_review": "Plain function.",
    }


def spans_line(root, plan=PLAN):
    def dev(call):
        title = call.inputs["ticket"]["title"]
        return change(next(f for f in CODE if f in title))

    script = {
        ("tpm", "clarify"): [{"work_type": "small feature", "size": "M", "spans_repos": True}],
        ("lead", "mission-plan"): [plan],
        ("dev", "implement"): dev,
    }
    return Line(root, script, hold=())


def merge_into(origin, line, key: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        git = lambda *a: subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True)  # noqa: E731
        git("clone", "-q", str(origin), ".")
        git("fetch", "-q", "origin", branch_for(key))
        git("-c", "user.name=p", "-c", "user.email=p@p", "merge", "-q", "--no-ff", "-m", f"Merge {key}", "FETCH_HEAD")
        git("push", "-q", "origin", "main")
    pr = next(p for p in line.githost.prs.values() if p["branch"] == branch_for(key))
    pr["review"], pr["state"] = "APPROVED", "MERGED"


def child(line, parent: str, cid: str) -> str | None:
    r = line.con.execute("SELECT ticket FROM mission_children WHERE parent = ? AND child_id = ?", (parent, cid))
    return r.fetchone()[0]


def ticks(line, n=4):
    for _ in range(n):
        line.tick()


def test_a_change_across_two_repos_is_one_pr_per_repo_and_done_when_both_land(two_repos):
    root, second = two_repos
    line = spans_line(root)
    first = line.origin
    key = line.ticket(*PARENT)
    line.tick()

    # the TPM was told the project's repos, and a change across them became a mission
    tpm = next(c for c in line.harness.calls if c.role == "tpm")
    assert tpm.inputs["repos"] == ["pilot-tasktracker", "web-app"]
    lead = next(c for c in line.harness.calls if c.role == "lead" and c.stage == "mission-plan")
    assert lead.inputs["repos"] == ["pilot-tasktracker", "web-app"]
    assert line.state(key) == "awaiting-mission-approval"
    line.say(key, "/approve-mission")
    line.tick()
    assert line.state(key) == "mission"
    # the parent shows every repo its children change
    assert projects.ticket_repo_names(line.con, key) == ["pilot-tasktracker", "web-app"]

    c1 = child(line, parent=key, cid="C1")
    ticks(line)
    assert line.state(c1) == "awaiting-review"
    assert line.orch.ticket(c1).repo == "pilot-tasktracker"
    merge_into(first, line, c1)
    ticks(line, 3)

    c2 = child(line, parent=key, cid="C2")
    assert c2, "the second child is filed once the first has landed"
    ticks(line)
    assert line.orch.ticket(c2).repo == "web-app"
    assert line.state(c2) == "awaiting-review"
    assert line.state(key) == "mission"  # one repo landed, the other not yet: not done
    merge_into(second, line, c2)
    ticks(line, 3)
    assert line.state(key) == "done"

    # one PR in each repo, each on its own repo's address
    urls = sorted(p["url"] for p in line.githost.prs.values())
    assert len(urls) == 2
    assert [sum(u.startswith(str(o)) for u in urls) for o in (first, second)] == [1, 1]
    # each repo's main has only its own child's change
    for origin, fn, other in ((first, "sub", "mul"), (second, "mul", "sub")):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "clone", "-q", str(origin), tmp], check=True, capture_output=True)
            text = (Path(tmp) / "calc" / "__init__.py").read_text()
        assert f"def {fn}(" in text and f"def {other}(" not in text
    view = MS.view(line.con, key)
    assert [c["repo"] for c in view["children"]] == ["pilot-tasktracker", "web-app"]
    # a mission across repos has no single main to check, so it says so instead of pretending to
    assert any("no `sealed:` section" in c for c in line.bot_comments(key))
    # both children are in the project, children of the same ticket
    assert {line.con.execute("SELECT project FROM tickets WHERE key = ?", (k,)).fetchone()[0] for k in (c1, c2)} == {
        "default"
    }


def test_a_project_with_one_repo_is_not_asked_about_repos(factory_root):
    line = Line(factory_root, {("tpm", "clarify"): [{"work_type": "small feature", "size": "S"}]})
    line.ticket()
    line.tick()
    tpm = next(c for c in line.harness.calls if c.role == "tpm")
    assert "repos" not in tpm.inputs  # nothing changes for a single-repo project: same inputs, same prompts


def test_a_child_cannot_name_a_repo_outside_the_project(two_repos):
    root, _ = two_repos
    bad = json.loads(json.dumps(PLAN))
    bad["children"][1]["repo"] = "somewhere-else"
    line = spans_line(root, bad)
    key = line.ticket(*PARENT)
    line.tick()
    assert line.state(key) == "escalated"
    assert "not one of this project's repos" in line.bot_comments(key)[-1]


def test_the_repo_a_child_runs_on_is_decided_by_the_project_not_the_model(two_repos):
    root, _ = two_repos
    line = spans_line(root)
    spec = line.f.spec.repos
    # another project that owns only the first repo: a child there can never land on the second
    line.con.execute("INSERT INTO projects (id, name, tracker_keys, created_at) VALUES ('p2', 'P2', 'PTWO', 1)")
    line.con.execute("INSERT INTO project_repos (project, repo, position) VALUES ('p2', 'pilot-tasktracker', 0)")
    assert projects.child_repo(line.con, "p2", "web-app", spec) == "pilot-tasktracker"
    assert projects.child_repo(line.con, "default", "web-app", spec) == "web-app"
    assert projects.child_repo(line.con, "default", "", spec) == "pilot-tasktracker"
    assert projects.child_repo(line.con, "default", "nope", spec) == "pilot-tasktracker"


def test_repos_in_use_by_a_mission_child_cannot_be_taken_from_the_project(two_repos):
    root, _ = two_repos
    line = spans_line(root)
    key = line.ticket(*PARENT)
    line.tick()
    line.say(key, "/approve-mission")
    line.tick()
    line.tick()
    busy = projects.unfinished_repos(line.con, "default", {"done", "rejected"})
    assert busy == {"pilot-tasktracker", "web-app"}


def test_the_mission_plan_check_names_unknown_repos():
    plan = MissionPlan.model_validate(PLAN)
    assert MS.validate(plan, ["pilot-tasktracker", "web-app"]) == []
    assert MS.validate(plan, ["pilot-tasktracker"]) == [
        "C2 names repo 'web-app', which is not one of this project's repos"
    ]
    assert MS.validate(plan) == []  # a project with one repo is not checked: the name is ignored


def test_two_repos_that_would_share_a_clone_folder_are_refused(factory_root, tmp_path):
    from swfactory.config import validate

    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    base = cfg["repos"]["pilot-tasktracker"]["url"]
    cfg["repos"]["twin"] = {"url": base.replace("/origin.git", "/other/origin.git"), "default_branch": "main"}
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    assert any("would share one clone" in p for p in validate(factory_root))
