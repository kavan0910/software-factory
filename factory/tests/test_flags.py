"""Feature flags end to end (flags.py): a real app that reads them, real releases, a real rollout and switch-off."""

import json

import pytest
from conftest import FIXTURE_FILES
from test_catchup import push_main
from test_extras import to_plan
from test_phase9 import merge, ticks
from test_phase10 import lines, release_line, release_root  # noqa: F401 - fixtures

from swfactory import config, db, flags
from swfactory.profile import FlagsProfile
from swfactory.release import Instance, LocalStaging

FLAG = "new-div"
READER = (
    "import json\nimport os\nimport random\n\n\ndef on(name):\n"
    "    share = json.loads(os.environ.get('APP_FEATURE_FLAGS') or '{}').get(name, 0)\n"
    "    return random.random() * 100 < share\n"
)
CALC = "from calc.switch import on\n\n\ndef add(a, b):\n    return a + b\n"
PLAN = {
    "size": "S",
    "touches_schema": True,
    "flag": FLAG,
    "subtasks": [{"id": "1", "title": "Add div", "owner": "dev", "files": ["calc/__init__.py", "flags.json"]}],
}
TEST = "import unittest\n\nfrom calc import div\n\n\nclass T(unittest.TestCase):\n    def test_off(self):\n        self.assertEqual(div(1, 0), 0)\n"  # noqa: E501


def change(body="a // b", declared='{"new-div": {"default": false}}\n', guard=True):
    code = f"\n\ndef div(a, b):\n    if not on('{FLAG}'):\n        return 0\n    return {body}\n"
    if not guard:
        code = "\n\ndef div(a, b):\n    return a // b if b else 0\n"
    edits = [
        {"path": "calc/__init__.py", "action": "append", "content": code},
        {"path": "tests/test_div.py", "action": "write", "content": TEST},
    ]
    if declared:
        edits.append({"path": "flags.json", "action": "write", "content": declared})
    return {"edits": edits, "tests_added": ["tests/test_div.py"], "summary": "div behind a flag", "self_review": "ok"}


@pytest.fixture
def flagged(release_root, lines, tmp_path):  # noqa: F811
    """A line whose repo declares feature flags."""

    def make(*dev, plan=PLAN):
        line = release_line(release_root, lines, list(dev))
        line.harness.script[("lead", "plan")] = lambda call: plan
        profile = FIXTURE_FILES[".factory/profile.yaml"] + "flags:\n  file: flags.json\n"
        files = {"flags.json": "{}\n", "calc/switch.py": READER, "calc/__init__.py": CALC}
        push_main(line, tmp_path, {".factory/profile.yaml": profile, **files})
        return line

    return make


def released(line) -> str:
    key = to_plan(line)
    line.say(key, "/approve-plan")
    ticks(line, 3)
    assert line.state(key) == "awaiting-review", line.bot_comments(key)[-1]
    merge(line, key)
    line.tick()
    assert line.state(key) == "monitor"
    return key


def row(line):
    return dict(line.con.execute("SELECT * FROM flags").fetchone())


def served(line):
    r = line.con.execute("SELECT * FROM releases WHERE status = 'released'").fetchone()
    assert LocalStaging().alive(Instance(r["ref"], r["port"]))
    return r


def test_a_change_ships_off_and_is_turned_on_step_by_step(flagged):
    line = flagged(change("a // b if b else 0"))
    key = released(line)
    assert (row(line)["status"], row(line)["percent"]) == ("rolling", 0)  # released, and nobody has it yet
    first = served(line)
    line.tick()
    assert row(line)["percent"] == 10
    line.tick()
    assert row(line)["percent"] == 10  # the next step waits its hour
    for want in (50, 100):
        line.clock.advance(1.1)
        line.tick()
        assert row(line)["percent"] == want
    assert row(line)["status"] == "on" and "on for everyone" in line.bot_comments(key)[-1]
    now = served(line)
    assert now["id"] == first["id"] and now["ref"] != first["ref"]  # the same release, started with the flag on
    assert flags.state(line.con, "pilot-tasktracker") == {FLAG: 100}

    line.clock.advance(15 * 24)
    ticks(line, 2)
    [asked] = [i for i in line.tracker.all_issues() if i.title == f"Remove the feature flag {FLAG}"]
    assert row(line)["cleanup_ticket"] == asked.key


def test_a_breach_switches_the_flag_off_and_keeps_the_release(flagged):
    line = flagged(change("a // b"))  # div(1, 0) raises, only with the flag on
    key = released(line)
    line.tick()
    if row(line)["status"] == "rolling":  # 10% may miss the bad request; half of everyone won't
        line.clock.advance(1.1)
        line.tick()
    got = row(line)
    assert (got["status"], got["percent"]) == ("off", 0) and "requests failed" in got["why"]
    assert served(line)["status"] == "released" and line.state(key) == "monitor"
    inc = line.con.execute("SELECT * FROM incidents").fetchone()
    fix = next(i for i in line.tracker.all_issues() if i.key == inc["hotfix_ticket"]).description
    assert f"The flag {FLAG} was switched off" in fix and "rolled back" not in fix
    line.clock.advance(5)
    line.tick()
    assert row(line)["status"] == "off"  # never by itself
    flags.resume(line.con, "pilot-tasktracker", FLAG, line.clock(), "alice")
    assert (row(line)["status"], row(line)["step"]) == ("rolling", 0)
    with pytest.raises(ValueError, match="only one that stopped"):
        flags.resume(line.con, "pilot-tasktracker", FLAG, line.clock(), "alice")


def test_a_reverted_change_ends_its_rollout(flagged, tmp_path):
    line = flagged(change("a // b if b else 0"))
    released(line)
    sha = push_main(line, tmp_path, {"flags.json": "{}\n", "calc/__init__.py": CALC, "tests/test_div.py": None})
    line.con.execute("UPDATE releases SET sha = ? WHERE status = 'released'", (sha,))
    line.tick()
    assert (row(line)["status"], row(line)["percent"]) == ("removed", 0)


def test_a_rollout_that_cannot_run_waits_for_a_person_with_the_flag_off(flagged, monkeypatch):
    line = flagged(change("a // b if b else 0"))
    released(line)
    from swfactory import release

    monkeypatch.setattr(release, "run_canary", lambda *a, **k: 1 / 0)
    line.tick()
    assert (row(line)["status"], row(line)["percent"]) == ("held", 0) and "ZeroDivisionError" in row(line)["why"]
    served(line)
    assert any("rollout of new-div stopped" in n[0] for n in line.notes)


@pytest.mark.parametrize(
    "bad, why",
    [
        (change(declared=None), "is not in flags.json"),
        (change(declared='{"new-div": {"default": true}}\n'), 'must have "default": false'),
        (change(guard=False), "nothing in the change reads the flag"),
        (change(declared="{nope"), "not valid JSON"),
    ],
)
def test_verify_refuses_a_flag_that_would_not_hold_the_change_back(flagged, bad, why):
    line = flagged(bad, bad, bad, bad)
    key = to_plan(line)
    line.say(key, "/approve-plan")
    line.tick()
    line.tick()
    seen = [e for c in line.harness.calls if c.role == "dev" for e in c.inputs.get("failing_evidence") or []]
    assert any(why in e["output_tail"] for e in seen), (seen, line.state(key))


def test_a_risky_plan_without_a_flag_needs_a_person(flagged):
    line = flagged(change(), plan={**PLAN, "flag": ""})
    key = to_plan(line)
    assert line.state(key) == "awaiting-plan-approval"
    assert "no feature flag, so it reaches everyone at once" in line.bot_comments(key)[-1]


def test_a_repo_without_flags_is_untouched(line):
    key = to_plan(line)
    assert "flag" not in line.bot_comments(key)[-1]
    lead = next(c for c in line.harness.calls if c.stage == "plan")
    assert "feature_flags" not in lead.inputs


def test_the_settings_refuse_what_cannot_work():
    with pytest.raises(ValueError, match="rise and end at 100"):
        config.ReleaseSpec(flag_steps=[50, 10, 100])
    for file, env in (("../x.json", "FLAGS"), ("/etc/x.json", "FLAGS"), ("flags.json", "PATH")):
        with pytest.raises(ValueError):
            FlagsProfile(file=file, env=env)
    assert flags.journeys_for(10, 10) == 50 and flags.journeys_for(100, 10) == 10


def test_an_existing_database_gets_the_table():
    con = db.connect(":memory:")
    con.execute("DROP TABLE flags")
    con.execute("PRAGMA user_version = 9")
    db.migrate(con)
    assert con.execute("SELECT COUNT(*) FROM flags").fetchone()[0] == 0
    assert json.dumps(flags.listing(con)) == "[]"
