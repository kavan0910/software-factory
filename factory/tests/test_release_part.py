"""The release part as the factory uses it: another one, and none. (Ours goes through test_phase10.py.)"""

from __future__ import annotations

import pytest
import yaml
from conftest import Line
from standin_release import Stage
from swf_records.parts import StagingError
from test_phase9 import merge, ticks

from swfactory import parts, records
from swfactory.config import FactoryConfigError, load_factory
from swfactory.release import exercise

DIV = {
    "edits": [
        {"path": "calc/__init__.py", "action": "append", "content": "\n\ndef div(a, b):\n    return a / b\n"},
        {"path": "tests/test_div.py", "action": "write", "content": "from calc import div  # noqa: F401\n"},
    ],
    "tests_added": ["tests/test_div.py"],
    "summary": "div",
    "self_review": "ok",
}


@pytest.fixture
def use(factory_root):
    def go(name):
        p = factory_root / "factory.yaml"
        d = yaml.safe_load(p.read_text())
        d["subsystems"]["release"] = name
        d["release"] = {"enabled": True, "journeys": 5}
        p.write_text(yaml.safe_dump(d, sort_keys=False))
        return factory_root

    return go


def reviewed(line) -> str:
    key = line.ticket(title="Add a div helper", desc="We need it in the calc module.")
    line.tick()
    line.say(key, "\n".join(f"{i}. yes" for i in range(1, 6)))
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    ticks(line, 2)
    assert line.state(key) == "awaiting-review"
    return key


def land(line) -> str:
    key = reviewed(line)
    merge(line, key)
    line.tick()
    return key


def test_another_part_puts_it_up_and_the_line_decides(use):
    line = Line(use("standin_release:make"), {("dev", "implement"): lambda call: DIV}, hold=())
    stage = line.orch.staging
    assert isinstance(stage, Stage)
    key = land(line)
    assert line.state(key) == "monitor"
    [r] = records.releases(line.con, ticket=key)
    assert (r.status, r.where) == ("released", "elsewhere") and list(stage.up.values()) == [int(r.id)]
    assert stage.ran == [("start", int(r.id), True)]


def test_a_bad_one_is_rolled_back_and_opens_an_incident(use):
    line = Line(use("standin_release:make"), {("dev", "implement"): lambda call: DIV}, hold=())
    line.orch.staging.failing = True
    key = land(line)
    assert line.state(key) == "done" and not line.orch.staging.up
    [inc] = line.con.execute("SELECT * FROM incidents").fetchall()
    assert inc["cause_ticket"] == key and "its log" in inc["evidence_json"]


def test_one_that_does_not_come_up_waits_for_a_person(use):
    line = Line(use("standin_release:make"), {("dev", "implement"): lambda call: DIV}, hold=())
    line.orch.staging.refuses = True
    key = land(line)
    assert line.state(key) == "escalated" and "no room" in line.bot_comments(key)[-1]


def test_with_no_part_a_merge_goes_to_the_watch_for_reverts(use):
    line = Line(use("off"), {("dev", "implement"): lambda call: DIV}, hold=())
    key = land(line)
    assert line.state(key) == "monitor" and not records.releases(line.con)
    with pytest.raises(StagingError, match="no release part"):
        exercise(line.f, line.workspace)


def test_turned_off_while_a_canary_waits_nobody_calls_it_healthy(use):
    line = Line(use("off"), hold=())
    key = line.ticket()
    line.orch.intake()
    line.con.execute("UPDATE tickets SET state = 'canary' WHERE key = ?", (key,))
    line.orch.step(key)
    assert line.state(key) == "escalated"
    line.con.execute("UPDATE tickets SET state = 'deploy' WHERE key = ?", (key,))
    line.orch.step(key)
    assert line.state(key) == "monitor"


@pytest.mark.parametrize("name", ["nonsense", "no_such_package:make", "standin_release:nope"])
def test_a_part_that_cannot_be_loaded_stops_the_factory(use, name):
    with pytest.raises(FactoryConfigError, match="subsystems.release"):
        load_factory(use(name))


def test_a_part_with_something_missing_stops_the_line(use):
    with pytest.raises(parts.BadPart):
        Line(use("standin_planning:make"))
