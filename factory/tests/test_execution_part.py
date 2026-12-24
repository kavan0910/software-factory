"""The execution part as the factory uses it: another one, and none. (Ours goes through test_build.py.)"""

from __future__ import annotations

import pytest
import yaml
from conftest import Line, commit
from standin_execution import Bench
from swf_records.testing import ExecutionContract
from test_phase9 import ticks

from swfactory import execution_part, parts
from swfactory.config import FactoryConfigError, load_factory

SUB = "\n\ndef sub(a, b):\n    return a - b\n"
TEST = "import unittest\n\nfrom calc import sub\n\n\nclass T(unittest.TestCase):\n    def test_sub(self):\n"
TEST += "        self.assertEqual(sub(3, 2), 1)\n"


class TestStandIn(ExecutionContract):
    def make(self):
        return Bench()


@pytest.fixture
def use(factory_root):
    def go(name):
        p = factory_root / "factory.yaml"
        d = yaml.safe_load(p.read_text())
        d["subsystems"]["execution"] = name
        p.write_text(yaml.safe_dump(d, sort_keys=False))
        return factory_root

    return go


def approved(line, before=lambda path: None) -> str:
    key = line.ticket(title="Add a sub helper", desc="We need it in the calc module.")
    line.tick()
    line.say(key, "\n".join(f"{i}. yes" for i in range(1, 6)))
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    return key


def edits(code, *more):
    def write(job):
        calc = job.look.read("calc/__init__.py").split("\n\ndef sub")[0] + code
        return [
            {"path": "calc/__init__.py", "action": "write", "content": calc},
            {"path": "tests/test_sub.py", "action": "write", "content": TEST},
            *more,
        ]

    return write


def test_another_part_builds_and_the_factory_judges(use):
    line = Line(use("standin_execution:own"), hold=())
    own = line.orch.building
    rounds = iter([SUB.replace("a - b", "a + b"), SUB])
    own.edits = lambda job: edits(next(rounds))(job)
    key = approved(line)
    ticks(line, 3)
    assert line.state(key) == "awaiting-review"
    first, second = own.jobs  # its first try failed the repo's tests, whatever it thought of it
    assert not first.evidence and second.loop == 1 and "sub" in second.so_far
    assert "test:unit" in [e["check"] for e in second.evidence] and first.plan.status == "approved"
    assert not [c for c in line.harness.calls if c.role == "dev"]
    # it reads the repo, and nothing outside it
    assert "def add" in own.saw["calc/__init__.py"]
    assert own.saw["../outside"] is own.saw["link.py"] is own.saw["tests/sealed/x.py"] is None


def test_its_edits_go_through_the_same_rules(use):
    line = Line(use("standin_execution:own"), hold=())
    line.orch.building.edits = edits(SUB, {"path": "calc/secret.py", "action": "write", "content": "KEY = 2\n"})
    key = approved(line)
    line.tick()
    assert ("implement", "plan") in line.transitions(key)  # a sensitive file nobody approved: back to a person
    path = line.workspace.worktree(key)
    assert not (path / "calc" / "secret.py").exists() and "def sub" not in (path / "calc" / "__init__.py").read_text()


def test_it_cannot_follow_a_link_out_of_the_checkout_or_see_what_is_hidden(tmp_path):
    tree = commit(tmp_path / "tree", {"a.py": "a", "tests/sealed/x.py": "hidden"})
    (tmp_path / "key").write_text("secret")
    (tree / "link.py").symlink_to(tmp_path / "key")
    look = execution_part.Reading(tree, ["tests/sealed"])
    assert look.files() == ["a.py", "link.py"] and look.read("a.py") == "a" and look.seen == {"a.py"}
    for path in ("link.py", "../key", "/etc/hosts", "tests/sealed/x.py", "TESTS/sealed/x.py", ".git/config", "none.py"):
        assert look.read(path) is None, path


def test_with_no_part_a_person_builds_and_the_factory_checks(use):
    line = Line(use("off"), hold=())
    key = approved(line)
    line.tick()
    assert line.state(key) == "handed-off" and "Ready to be built" in line.bot_comments(key)[-1]
    path = line.workspace.worktree(key)
    assert str(path) not in line.bot_comments(key)[-1] and any(str(path) in n[1] for n in line.notes)
    calc = path / "calc" / "__init__.py"
    was = calc.read_text()
    calc.write_text(was + SUB.replace("a - b", "a + b"))
    (path / "tests" / "test_sub.py").write_text(TEST)
    assert line.orch.resume_handoff(key) == "verify"
    line.tick()
    assert line.state(key) == "handed-off"  # it failed: back to the same person, with what failed
    assert "test:unit" in (path / ".factory-handoff" / "HANDOFF.md").read_text()
    calc.write_text(was + SUB)
    line.orch.resume_handoff(key)
    line.tick()
    assert line.state(key) == "awaiting-review" and not [c for c in line.harness.calls if c.role == "dev"]


@pytest.fixture
def handed(use):
    """A ticket that waits for a person to build it: the line, its key and its worktree."""
    line = Line(use("off"), hold=())
    key = approved(line)
    line.tick()
    assert line.state(key) == "handed-off"
    return line, key, line.workspace.worktree(key)


def test_a_sensitive_file_a_person_changed_needs_a_new_plan(handed):
    line, key, path = handed
    (path / "calc" / "__init__.py").open("a").write(SUB)
    (path / "calc" / "secret.py").write_text("KEY = 2\n")
    line.orch.resume_handoff(key)
    line.tick()
    assert ("implement", "plan") in line.transitions(key) and ("handed-off", "verify") not in line.transitions(key)
    assert "calc/secret.py" in str(line.orch.ticket(key).flags["needs_sensitive"])


def test_a_sensitive_file_is_seen_when_it_was_renamed(tmp_path):
    tree = commit(tmp_path / "tree", {"auth.py": "KEY = 1\n" * 20})
    (tree / "auth.py").rename(tree / "plain.py")
    assert execution_part._touched(tree, "HEAD") == ["auth.py", "plain.py"]


def test_what_is_reserved_is_refused_until_it_is_undone(handed):
    line, key, path = handed
    (path / "calc" / "__init__.py").open("a").write(SUB)
    profile = path / ".factory" / "profile.yaml"
    was = profile.read_text()
    profile.write_text(was + "# mine\n")
    with pytest.raises(ValueError, match="reserved for the factory"):
        line.orch.resume_handoff(key)
    assert line.state(key) == "handed-off"
    profile.write_text(was)
    assert line.orch.resume_handoff(key) == "verify"


def test_a_hook_that_refuses_an_edit_refuses_a_persons_too(handed):
    line, key, path = handed
    calc = path / "calc" / "__init__.py"
    was = calc.read_text()
    calc.write_text(was + 'KEY = "AKIA' + "A" * 16 + '"\n')
    with pytest.raises(ValueError, match="AWS access key"):
        line.orch.resume_handoff(key)
    assert line.state(key) == "handed-off"
    calc.write_text(was + SUB)
    assert line.orch.resume_handoff(key) == "verify"


@pytest.mark.parametrize("loose", [False, True])
@pytest.mark.parametrize("by_hand", [False, True])
def test_a_change_that_was_committed_is_refused_even_in_part(handed, loose, by_hand):
    """What verify reviews is what is not committed yet, so the rest would go unread."""
    line, key, path = handed
    if by_hand:  # an operator's own `factory handoff`
        line.orch.resume_handoff(key)
        line.orch.handoff(key, "ann")
    (path / "calc" / "__init__.py").open("a").write(SUB)
    line.workspace.commit(path, "mine")
    if loose:
        (path / "tests" / "test_sub.py").write_text(TEST)
    with pytest.raises(ValueError, match="git reset --soft"):
        line.orch.resume_handoff(key)
    assert line.state(key) == "handed-off"


@pytest.mark.parametrize("name", ["nonsense", "no_such_package:make", "standin_execution:nope"])
def test_a_part_that_cannot_be_loaded_stops_the_factory(use, name):
    with pytest.raises(FactoryConfigError, match="subsystems.execution"):
        load_factory(use(name))


def test_a_part_with_something_missing_stops_the_line(use):
    with pytest.raises(parts.BadPart):
        Line(use("standin_release:make"))
