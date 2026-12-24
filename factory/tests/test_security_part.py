"""The security part can be ours, someone else's or none, and none never reads as safe. What was in the factory's
database moves to ours whole."""

from __future__ import annotations

import sqlite3
import subprocess
import sys

import pytest
import standin_security
import yaml
from conftest import Line
from swf_records.parts import Attacked
from swf_records.testing import SecurityContract
from test_build import SUB, dev, drive_to_implement

from swfactory import cli, db, security_part
from swfactory.config import FactoryConfigError, load_factory

ROUTE = {"own": 0, "standing": 0, "similar_routes": 0, "changed_routes": 1, "changed_passed": 1, "changed_not_tried": 0,
         "passed": 1, "blocked_the_change": 0, "advice": 0, "could_not_run": 0}  # fmt: skip


def use(root, name) -> None:
    y = root / "factory.yaml"
    said = yaml.safe_load(y.read_text())
    said["subsystems"]["security"] = name
    said["security"]["enabled"] = True
    y.write_text(yaml.safe_dump(said, sort_keys=False))


def started(root, name, script=None) -> Line:
    use(root, name)
    return Line(root, script or {("dev", "implement"): [dev(SUB)]}, hold=())


# ------------------------------------------------------------------------------------------------ which part


class TestStandIn(SecurityContract):
    def make(self):
        return standin_security.make(None)


def test_a_ticket_goes_through_with_somebody_elses_part(factory_root):
    again = {"edits": [], "summary": "again"}
    line = started(factory_root, "standin_security:make", {("dev", "implement"): [dev(SUB), again]})
    part = line.orch.security
    said = {"check": "security check (high)", "output_tail": "GET /x: anyone can read it"}
    bad = {**ROUTE, "changed_passed": 0, "passed": 0, "blocked_the_change": 1}
    part.answers = [Attacked([said], bad), Attacked([], ROUTE)]
    key = drive_to_implement(line)
    for _ in range(3):
        line.tick()
    assert line.orch.security is part and part.ticks and [a[0] for a in part.asked] == [key, key]
    assert ("verify", "implement") in line.transitions(key) and line.state(key) == "awaiting-review"
    told = [str(c.inputs) for c in line.harness.calls if c.role == "dev"]
    assert "anyone can read it" in told[1]
    [pr] = line.githost.prs.values()
    assert "1 of 1 routes this change can reach refuse" in pr["body"] and "GET /x" not in pr["body"]
    pr["state"] = "MERGED"
    line.tick()
    assert (key, 1) in [(t[0], t[2]) for t in part.told if len(t) == 3] and line.state(key) == "monitor"
    assert not line.events("security_error")


def test_a_part_that_breaks_is_never_a_pass(factory_root):
    line = started(factory_root, "standin_security:make")
    line.orch.security.breaks = True
    key = drive_to_implement(line)
    assert line.state(key) == "escalated" and not line.githost.prs
    assert line.events("security_error") and any("could not run" in c for c in line.bot_comments(key))


def test_with_none_the_pull_request_says_nothing_was_attacked(factory_root):
    line = started(factory_root, "off")
    key = drive_to_implement(line)
    assert line.orch.security is None and line.state(key) == "awaiting-review"
    [pr] = line.githost.prs.values()
    assert "| security attacks on this change | not run (this factory has no security part)" in pr["body"]


def test_with_none_a_fix_for_a_flaw_waits_for_a_person(factory_root):
    line = started(factory_root, "off")
    line.con.execute(
        "INSERT INTO charter_tickets (charter, ticket, objective, signal, filed_at)"
        " VALUES ('no-open-flaws', 'FACT-1', 'o', 'finding:3', 1)"
    )
    key = drive_to_implement(line)
    assert line.state(key) == "escalated" and not line.githost.prs
    assert any("nobody has shown that the flaw is gone" in c for c in line.bot_comments(key))


def test_with_none_no_open_flaws_is_not_a_goal_that_is_met(factory_root):
    line = started(factory_root, "off")
    ch = line.f.charters["no-open-flaws"]
    with pytest.raises(ValueError, match="nobody can say"):
        line.orch.measure(ch, ch.objectives[0])


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("nonsense", "is not builtin, off"),
        ("no_such_package:make", "can't be loaded"),
        ("standin_security:nope", "has no function"),
    ],
)
def test_a_part_that_cannot_be_loaded_stops_the_factory(factory_root, name, why):
    use(factory_root, name)
    with pytest.raises(FactoryConfigError, match=why):
        load_factory(factory_root)


def test_a_part_with_something_missing_stops_the_line(factory_root):
    with pytest.raises(security_part.SecurityUnavailable):
        started(factory_root, "standin_security:unfinished")


def test_without_ours_its_commands_and_pages_say_so(factory_root):
    from fastapi.testclient import TestClient

    from swfactory.console.app import create_app

    use(factory_root, "off")
    for args in (["security", "findings"], ["redteam", "status"]):
        with pytest.raises(SystemExit, match="does not use the built-in Security Lab"):
            cli.main(["--root", str(factory_root), *args])
    c = TestClient(create_app(factory_root))
    assert c.get("/api/security").status_code == 404
    assert c.get("/api/auth/me").json()["parts"]["security"] is False


# ------------------------------------------------------------------------------------------------ the move


def before(root):
    """A factory whose findings are still in its own database, as every one was until now. Returns the database."""
    f = load_factory(root)
    con = db.connect(f.path(f.spec.paths.state_db))
    repo = "pilot-tasktracker"
    for cid, plants in (("rt-1", ""), ("rt-2", "idor-tasks")):
        con.execute(
            "INSERT INTO redteam_campaigns (id, target, plants, started_at, status, gaps_json)"
            " VALUES (?, ?, ?, 1, 'done', '[\"a gap\"]')",
            (cid, repo, plants),
        )
    for fid in (1, 2, 3, 7):  # the numbers in between are gone, and tickets still name the ones that are left
        con.execute(
            "INSERT INTO redteam_findings (id, campaign, title, severity, impact, ops_json, chain_dir, found_at,"
            " status, ticket, proofs_json)"
            " VALUES (?, 'rt-1', 'Readable', 'high', 'i', '{}', '/runs/x', 1, 'open', ?, '[{}]')",
            (fid, f"FACT-{fid}"),
        )
    con.execute("INSERT INTO redteam_ops (campaign, op, status, at) VALUES ('rt-1', 'GET /a', 'blocked', 1)")
    con.execute(
        "INSERT INTO security_checks (ticket, repo, finding, op, kind, outcome, verdict, at)"
        " VALUES ('FACT-1', ?, 1, 'GET /a', 'own', 'blocked', 'pass', 1)",
        (repo,),
    )
    con.execute("INSERT INTO source_scans (id, repo, sha, status, started_at) VALUES (4, ?, 'a', 'done', 1)", (repo,))
    con.execute("INSERT INTO source_parts (scan, file, start, end) VALUES (4, 'a.py', 1, 9)")
    con.execute(
        "INSERT INTO source_findings (fp, repo, source, first_scan, last_scan, severity, title, file, why, status,"
        " found_at) VALUES ('f', ?, 'review', 4, 4, 'low', 'Weak hash', 'a.py', 'w', 'open', 1)",
        (repo,),
    )
    said = (1, "blocked"), (1, "reproduced"), (2, "blocked"), (3, "inconclusive")
    for i, (fid, outcome) in enumerate(said):
        db.event(con, f"FACT-{fid}", "redteam_verified", 5.0 + i, finding=fid, outcome=outcome)
    db.set_control(con, "security_scan_queue", repo)
    db.set_control(con, f"security_scan_at:{repo}", "123.0")
    db.set_control(con, "hold", "plan")
    con.close()
    return f.path(f.spec.paths.state_db)


OLD = {
    "redteam_findings": "id, campaign, title, severity, cwe, impact, ops_json, chain_dir, verified, control_clean,"
    " ticket, found_at, filed_at, fixed_at, status, proofs_json"
}


def rows(path) -> dict:
    con = sqlite3.connect(path)
    get = lambda what, more="": con.execute(f"SELECT {what} {more}").fetchall()  # noqa: E731
    out = {t: get(OLD.get(t, "*"), f"FROM {t} ORDER BY rowid") for t in security_part.ROWS.tables}
    out["control"] = get("key, value", "FROM control WHERE key GLOB 'security_scan*' ORDER BY key")
    con.close()
    return out


def tables_of(path) -> set[str]:
    con = sqlite3.connect(path)
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


OPEN = """
import sys
from swfactory import db, moving, security_part
from swfactory.config import load_factory
f = load_factory(sys.argv[1])
con = db.connect(f.path(f.spec.paths.state_db))
"""
GO = "security_part.builtin(f, con)\n"
DIE = "import os\ndie = lambda *a, **k: os._exit(9)\n"


def start(root, code):
    return subprocess.Popen([sys.executable, "-c", OPEN + code, str(root)], stderr=subprocess.PIPE, text=True)


def test_everything_moves_and_nothing_changes(secures, factory_root):
    state = before(factory_root)
    was = rows(state)
    assert all(was.values())
    con = db.connect(state)
    lab = security_part.builtin(load_factory(factory_root), con).lab
    home = state.with_suffix(".security.db")
    assert rows(home) == was and not tables_of(state) & set(security_part.ROWS.tables)
    assert home.stat().st_mode & 0o077 == 0  # it holds working attacks
    [kept] = (state.parent / "backups").glob("*-before-security-moved-*.db")
    assert rows(kept) == was and kept.stat().st_mode & 0o077 == 0
    # what the last retest said was only in the events: it is on the finding now
    said = [tuple(r) for r in lab.con.execute("SELECT id, still_works, checked_at FROM redteam_findings ORDER BY id")]
    assert said == [(1, 1, 6.0), (2, 0, 7.0), (3, None, 8.0), (7, None, None)]
    assert db.get_control(con, "hold") == "plan" and not db.get_control(con, "security_scan_queue", "")


def test_the_old_tables_do_not_come_back(secures, factory_root):
    """They used to be made at every start."""
    state = before(factory_root)
    f = load_factory(factory_root)
    security_part.builtin(f, db.connect(state))
    for _ in range(2):
        con = db.connect(state)
        assert not tables_of(state) & set(security_part.ROWS.tables)
        assert security_part.builtin(f, con).lab.con.execute("SELECT count(*) FROM redteam_findings").fetchone()[0] == 4
    assert len(list((state.parent / "backups").glob("*security*"))) == 1


def test_a_database_from_before_there_were_migrations_still_gets_here(secures, tmp_path):
    """Version 1 had only the first two tables, without the columns that came later."""
    from swfactory.security_tables import migrate

    raw = sqlite3.connect(tmp_path / "old.db")
    migrate(raw)
    raw.execute("INSERT INTO redteam_campaigns (id, target, started_at, status) VALUES ('rt-0', 'app', 1, 'done')")
    raw.commit()
    raw.close()
    con = db.connect(tmp_path / "old.db")
    own = security_part._builtin(con).lab.con
    assert own.execute("SELECT id, gaps_json FROM redteam_campaigns").fetchone()[:] == ("rt-0", "[]")


@pytest.mark.parametrize(
    "at",
    [
        "moving.back_up = die\n",
        "import dataclasses\nsecurity_part.ROWS = dataclasses.replace(security_part.ROWS, after=die)\n",
        "real = db.set_control\ndb.set_control = lambda c, k, v: die() if k == moving.MOVED else real(c, k, v)\n",
        "moving._digest = die\n",
        "import sqlite3\ncon.set_authorizer(\n"
        "    lambda a, x, *_: die() if a == sqlite3.SQLITE_DROP_TABLE and x == 'redteam_ops' else sqlite3.SQLITE_OK)\n",
    ],
    ids=["backup", "during the copy", "before the mark", "before the check", "half the tables dropped"],
)
def test_killed_at_any_point_the_next_start_finishes_it(secures, factory_root, at):
    state = before(factory_root)
    was = rows(state)
    p = start(factory_root, DIE + at + GO)
    assert p.wait(60) == 9, p.stderr.read()
    assert rows(state) == was  # whole until the very end
    p = start(factory_root, GO)
    assert p.wait(60) == 0, p.stderr.read()
    assert rows(state.with_suffix(".security.db")) == was
    assert not tables_of(state) & set(security_part.ROWS.tables)


def test_four_processes_that_start_at_once_move_it_once(secures, factory_root):
    state = before(factory_root)
    was = rows(state)
    for p in [start(factory_root, GO) for _ in range(4)]:
        assert p.wait(90) == 0, p.stderr.read()
    assert rows(state.with_suffix(".security.db")) == was
    assert len(list((state.parent / "backups").glob("*security*"))) == 1


def test_when_the_two_differ_nothing_is_removed(secures, factory_root):
    state = before(factory_root)
    assert start(factory_root, DIE + "moving._digest = die\n" + GO).wait(60) == 9
    con = db.connect(state)
    con.execute("UPDATE redteam_findings SET status = 'fixed' WHERE id = 1")
    was = rows(state)
    with pytest.raises(security_part.SecurityUnavailable, match="redteam_findings"):
        security_part.builtin(load_factory(factory_root), con)
    assert rows(state) == was


def test_off_leaves_what_was_stored_where_it_is(factory_root):
    state = before(factory_root)
    was = rows(state)
    use(factory_root, "off")
    assert security_part.part(load_factory(factory_root), db.connect(state)) is None
    assert rows(state) == was and not state.with_suffix(".security.db").exists()


def test_the_cap_and_the_cost_count_the_right_calls(secures, line):
    """A scan stops at its cap by what its own calls cost; the page counts real money only."""
    for key, harness, cost in (("scan-1", "fake", 4.0), ("scan-1", "claude-cli", 2.0), ("scan-12", "claude-cli", 8.0),
                               ("rt-1", "claude-cli", 1.0), ("rt-1-a2", "claude-cli", 0.5)):  # fmt: skip
        line.con.execute(
            "INSERT INTO runs (ticket, agent, stage, attempt, harness, model, cost_usd, status, path, started_at)"
            " VALUES (?, 'a', 's', 1, ?, 'm', ?, 'ok', '', 1)",
            (key, harness, cost),
        )
    lab = line.lab
    assert lab.spent(["scan-1"]) == 6.0 and lab.spent(["scan-1"], real=True) == 2.0
    assert lab.spent(["rt-1", "scan-1"], real=True) == 3.5 and lab.spent([]) == 0
