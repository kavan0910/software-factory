"""A line that releases for real, as local processes: what several test files share."""

import pytest
import yaml
from conftest import Line
from swf_records.parts import Live
from test_phase9 import ticks

ANSWERS = "\n".join(f"{i}. yes" for i in range(1, 6))
BAD_DIV = "\n\ndef div(a, b):\n    return a // b\n"  # div(6, 3) == 2 passes; div(1, 0) raises on staging
GOOD_DIV = "\n\ndef div(a, b):\n    return a // b if b else 0\n"


def div_change(code: str, fix: bool = False) -> dict:
    test = (
        "import unittest\n\nfrom calc import div\n\n\nclass DivTest(unittest.TestCase):\n"
        "    def test_div(self):\n        self.assertEqual(div(6, 3), 2)\n"
    )
    if fix:
        test += "\n    def test_div_by_zero(self):\n        self.assertEqual(div(1, 0), 0)\n"
    edits = [{"path": "tests/test_div.py", "action": "write", "content": test}]
    if fix:
        edits.append(
            {
                "path": "calc/__init__.py",
                "action": "replace",
                "find": "    return a // b\n",
                "content": "    return a // b if b else 0\n",
            }
        )
    else:
        edits.append({"path": "calc/__init__.py", "action": "append", "content": code})
    return {"edits": edits, "tests_added": ["tests/test_div.py"], "summary": "div", "self_review": "ok"}


@pytest.fixture
def release_root(factory_root):
    pytest.importorskip("swf_release")
    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["release"] = {"enabled": True, "staging": "local", "error_budget": 0.02, "p95_ms": 2000, "journeys": 5}
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    return factory_root


@pytest.fixture
def lines():
    made = []
    yield made
    from swf_release import LocalStaging

    for line in made:  # stop every release process a test left running
        for r in line.con.execute("SELECT * FROM releases WHERE ref != ''"):
            LocalStaging().stop(Live(r["ref"], r["port"] or 0))


def release_line(root, lines, dev) -> Line:
    line = Line(root, {("dev", "implement"): dev}, hold=())
    lines.append(line)
    return line


def to_review(line, title: str, desc: str = "We need it in the calc module.") -> str:
    key = line.ticket(title=title, desc=desc)
    line.tick()
    line.say(key, ANSWERS)
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    ticks(line, 2)
    assert line.state(key) == "awaiting-review", line.state(key)
    return key
