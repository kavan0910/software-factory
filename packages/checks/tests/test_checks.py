"""The checks with nothing of the factory installed."""

from __future__ import annotations

import subprocess

import pytest
from swf_checks import cli
from swf_checks.runner import LocalRunner
from swf_records import Plan, read, write

PROFILE = """name: x
commands: {{ test: {{ unit: "{unit}" }}, lint: "true" }}
sensitive_paths: [auth.py]
"""


def git(tree, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *who, *args], cwd=tree, check=True, capture_output=True)


@pytest.fixture
def tree(tmp_path):
    t = tmp_path / "tree"
    (t / ".factory").mkdir(parents=True)
    (t / ".factory" / "profile.yaml").write_text(PROFILE.format(unit="test -f calc.py"))
    (t / "calc.py").write_text("x = 1\n")
    (t / "auth.py").write_text("KEY = 1\n")
    git(t, "init", "-q", "-b", "main")
    git(t, "add", "-A")
    git(t, "commit", "-qm", "x")
    git(t, "checkout", "-qb", "mine")
    return t


def plan(path, **more):
    step = {"id": "S1", "title": "x", "files": ["calc.py"]}
    write(path, Plan(**{"ticket": "S-1", "repo": "api", "title": "Add sub", "subtasks": [step], **more}))
    return path


def run(tree, *more):
    return cli.main(["run", "--tree", str(tree), *map(str, more)])


def statuses(path):
    return {c.name: c.status for c in read(path, "change").checks}


def test_a_change_that_does_what_it_said_is_ready(tree, tmp_path, capsys):
    (tree / "calc.py").write_text("x = 2\n")
    p, out = plan(tree / "plan.json", status="approved"), tree / "change.json"
    assert run(tree, "--plan", p, "-o", out) == 0 == run(tree, "--plan", p, "-o", out)  # its own files are not in it
    c = read(out, "change")
    assert c.ready and c.files == ["calc.py"] and (c.ticket, c.repo, c.branch, c.commit) == ("S-1", "api", "mine", "")
    assert set(statuses(out).values()) == {"pass"}
    git(tree, "commit", "-qam", "sub")  # the plan and the record are still loose, and are not part of it
    assert run(tree, "--plan", p, "-o", out) == 0
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tree, capture_output=True, text=True).stdout.strip()
    assert read(out, "change").commit == head


def test_it_does_not_say_more_than_it_checked(tree, tmp_path):
    (tree / "calc.py").write_text("x = 2\n")
    out, criteria = tmp_path / "c.json", [{"given": "a", "when": "b", "then": "c"}]
    assert run(tree, "--plan", plan(tmp_path / "p.json", status="approved", criteria=criteria), "-o", out) == 0
    assert statuses(out)["criteria"] == "warn" and read(out, "change").ready
    assert run(tree, "--plan", plan(tmp_path / "p.json", status="draft"), "-o", out) == 0
    assert statuses(out)["plan"] == "warn" and not read(out, "change").ready


def test_what_fails_is_shown_with_its_output(tree, tmp_path, capsys):
    (tree / "calc.py").unlink()
    assert run(tree, "-o", tmp_path / "c.json") == 1
    assert statuses(tmp_path / "c.json")["test:unit"] == "fail" and not read(tmp_path / "c.json").ready
    assert "test:unit: test -f calc.py" in capsys.readouterr().err


def test_a_change_cannot_rewrite_its_own_checks(tree, tmp_path):
    (tree / "calc.py").unlink()
    (tree / ".factory" / "profile.yaml").write_text(PROFILE.format(unit="true"))
    assert run(tree) == 1


def test_a_sensitive_file_needs_an_approved_plan_that_says_so(tree, tmp_path):
    (tree / "auth.py").write_text("KEY = 2\n")
    out = tmp_path / "c.json"
    for more, code in (
        ({"status": "approved"}, 1),
        ({"status": "draft", "touches_sensitive": True}, 1),
        ({"status": "approved", "touches_sensitive": True}, 0),
    ):
        assert run(tree, "--plan", plan(tmp_path / "p.json", **more), "-o", out) == code
    assert statuses(out)["kept to the plan"] == "warn" and "auth.py" in str(read(out).checks)


def test_nothing_changed_and_nothing_to_run_are_not_passes(tree, tmp_path):
    assert run(tree) == 1
    (tree / ".factory" / "profile.yaml").write_text("name: x\ncommands: {}\n")
    git(tree, "commit", "-qam", "no tests")
    git(tree, "branch", "-f", "main")
    (tree / "calc.py").write_text("x = 3\n")
    assert run(tree, "-o", tmp_path / "c.json") == 3
    assert statuses(tmp_path / "c.json")["tests"] == "unavailable" and not read(tmp_path / "c.json").ready


def test_a_repo_with_no_profile_is_told_so(tree, capsys):
    assert run(tree, "--profile", "none.yaml") == 2 and "git show" in capsys.readouterr().err


def test_a_command_does_not_get_your_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "secret")
    r = LocalRunner()
    r.prepare("x", tmp_path)
    assert "secret" not in r.run("x", "env").stdout
