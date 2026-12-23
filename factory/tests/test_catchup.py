"""A pull request stays mergeable while it waits: main is merged in on a conflict or an overlap, checked again and
pushed to the same pull request (catchup.py)."""

import subprocess

from test_build import SUB, dev, drive_to_implement

from swfactory import catchup

MARK = "<<<<<<< "


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def push_main(line, tmp_path, files: dict[str, str | None], msg="someone else's change", branch="main"):
    """Someone else's commit lands on main (or on the ticket's branch)."""
    src = tmp_path / f"other-{len(list(tmp_path.glob('other-*')))}"
    git(tmp_path, "clone", "-q", "-b", branch, str(line.origin), str(src))
    for rel, body in files.items():
        if body is None:
            (src / rel).unlink()
        else:
            (src / rel).parent.mkdir(parents=True, exist_ok=True)
            (src / rel).write_text(body)
    git(src, "add", *files)
    git(src, "-c", "user.name=o", "-c", "user.email=o@o", "commit", "-q", "-m", msg)
    git(src, "push", "-q", "origin", branch)
    return git(src, "rev-parse", "HEAD").strip()


MUL = "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n"  # the lines sub() was added on
BOTH = MUL + SUB


def waiting(build_line, *later):
    line = build_line({("dev", "implement"): [dev(SUB), *later]})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    return line, key


def on_branch(line, rel):
    return git(line.origin, "show", f"factory/fact-1:{rel}")


def test_a_conflict_is_resolved_verified_and_pushed_to_the_same_pull_request(build_line, tmp_path):
    line, key = waiting(build_line, {"edits": [{"path": "calc/__init__.py", "action": "write", "content": BOTH}]})
    before = git(line.origin, "rev-parse", "factory/fact-1").strip()
    main = push_main(line, tmp_path, {"calc/__init__.py": MUL, "docs.md": "from main\n"})
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-review", line.events("handler_error")
    assert ("awaiting-review", "implement") in line.transitions(key)

    call = [c for c in line.harness.calls if c.role == "dev"][-1]
    shown = call.inputs["files"]["calc/__init__.py"]
    assert MARK in shown and "def mul" in shown and "def sub" in shown
    assert [e["check"] for e in call.inputs["failing_evidence"]] == ["merge conflict in calc/__init__.py"]

    assert on_branch(line, "calc/__init__.py") == BOTH and len(line.githost.prs) == 1
    parents = git(line.origin, "log", "-1", "--format=%P", "factory/fact-1").split()
    assert parents == [before, main]  # a merge commit: what the reviewer read is still there, nothing was forced
    changes = (line.f.path("runs.nosync") / key / "changes.patch").read_text()
    assert "def sub" in changes and "docs.md" not in changes and "+def mul" not in changes  # main's work is not ours
    fl = line.orch.ticket(key).flags
    assert fl["profile_base"] == main and fl["catch_ups"] == 1 and not fl.get("catch_up")


def test_an_overlap_without_a_conflict_is_verified_again_without_the_dev(build_line, tmp_path):
    line, key = waiting(build_line)
    calls = sum(c.role == "dev" for c in line.harness.calls)
    top = '"""Arithmetic."""\n\n\ndef add(a, b):\n    return a + b\n'
    main = push_main(line, tmp_path, {"calc/__init__.py": top})
    assert catchup.would_conflict(line.origin, "factory/fact-1", main) == []
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-review" and ("awaiting-review", "verify") in line.transitions(key)
    assert sum(c.role == "dev" for c in line.harness.calls) == calls
    assert "Arithmetic" in on_branch(line, "calc/__init__.py") and "def sub" in on_branch(line, "calc/__init__.py")


def test_an_overlap_that_breaks_the_change_goes_back_to_the_dev(build_line, tmp_path):
    fix = {
        "edits": [{"path": "tests/test_sub.py", "action": "replace", "find": "from calc import sub", "content":
                   "import calc\n\nsub = calc.sub"}],
        "summary": "Import the module.",
    }  # fmt: skip
    line, key = waiting(build_line, fix)
    # main now has a test that fails with the ticket's own file present: right alone, wrong together
    guard = (
        "import pathlib\nimport unittest\n\n\nclass T(unittest.TestCase):\n    def test_style(self):\n"
        "        p = pathlib.Path('tests/test_sub.py')\n"
        "        self.assertNotIn('from calc import sub', p.read_text() if p.exists() else '')\n"
    )
    push_main(line, tmp_path, {"calc/__init__.py": '"""Doc."""\n\n\ndef add(a, b):\n    return a + b\n',
                               "tests/test_style.py": guard})  # fmt: skip
    for _ in range(3):
        line.tick()
    assert line.state(key) == "awaiting-review" and "import calc" in on_branch(line, "tests/test_sub.py")


def test_main_moving_elsewhere_or_after_approval_leaves_the_pull_request_alone(build_line, tmp_path):
    line, key = waiting(build_line)
    head = git(line.origin, "rev-parse", "factory/fact-1")
    push_main(line, tmp_path, {"docs.md": "unrelated\n"})
    line.tick()
    line.githost.prs[1]["review"] = "APPROVED"
    push_main(line, tmp_path, {"calc/__init__.py": '"""Doc."""\n\n\ndef add(a, b):\n    return a + b\n'})
    line.tick()
    assert line.state(key) == "awaiting-review" and git(line.origin, "rev-parse", "factory/fact-1") == head


def test_left_over_conflict_markers_never_reach_the_pull_request(build_line, tmp_path):
    lazy = {"edits": [{"path": "notes.md", "action": "write", "content": "looked at it\n"}], "summary": "Nothing."}
    line, key = waiting(build_line, lazy, lazy, lazy, lazy)
    push_main(line, tmp_path, {"calc/__init__.py": MUL})
    for _ in range(4):
        line.tick()
    assert line.state(key) == "escalated"
    assert MARK not in on_branch(line, "calc/__init__.py")
    assert "conflict markers are still in the file" in line.events("edit_rejected")[-1]["detail"]


def test_a_file_deleted_on_main_is_a_persons_choice(build_line, tmp_path):
    line, key = waiting(build_line)
    push_main(line, tmp_path, {"calc/__init__.py": None, "calc/core.py": MUL})
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-review"
    said = [c for c in line.bot_comments(key) if "disagree about calc/__init__.py" in c]
    assert len(said) == 1  # once, not on every poll
    assert not git(line.workspace.worktree(key), "status", "--porcelain").strip()


def test_a_branch_someone_else_pushed_to_is_left_to_them(build_line, tmp_path):
    line, key = waiting(build_line)
    push_main(line, tmp_path, {"extra.md": "by a person\n"}, branch="factory/fact-1")
    push_main(line, tmp_path, {"calc/__init__.py": MUL})
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-review"
    assert "extra.md" in git(line.origin, "ls-tree", "--name-only", "factory/fact-1")
    assert len(line.events("catch_up_skipped")) == 1


def test_updates_are_bounded_and_can_be_switched_off(build_line, tmp_path):
    line, key = waiting(build_line)
    line.f.spec.catch_up.max_updates = 0
    push_main(line, tmp_path, {"calc/__init__.py": MUL})
    line.tick()
    assert line.state(key) == "awaiting-review" and "not updated any more" in line.bot_comments(key)[-1]
    line.f.spec.catch_up.enabled = False
    push_main(line, tmp_path, {"calc/__init__.py": MUL + "\n\nZ = 1\n"})
    line.tick()
    assert line.state(key) == "awaiting-review" and not line.events("caught_up")


def test_a_crash_half_way_through_the_merge_starts_it_again(build_line, tmp_path):
    line, key = waiting(build_line, {"edits": [{"path": "calc/__init__.py", "action": "write", "content": BOTH}]})
    main = push_main(line, tmp_path, {"calc/__init__.py": MUL})
    line.workspace.head_of(str(line.origin), "main")
    catchup._merge(line.workspace.worktree(key), main)  # and then the process died: the ticket's flags know nothing
    line.tick()
    line.tick()
    assert line.state(key) == "awaiting-review" and on_branch(line, "calc/__init__.py") == BOTH
