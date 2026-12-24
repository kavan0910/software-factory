"""The knowledge part can be ours, someone else's or none. What was in the factory's database moves to ours whole."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import standin_knowledge
import yaml
from conftest import Line
from swf_records.testing import KnowledgeContract
from test_build import SUB, dev, drive_to_implement

from swfactory import cli, db, knowledge_part, projects
from swfactory.config import FactoryConfigError, load_factory


def use(root, name) -> None:
    y = root / "factory.yaml"
    said = yaml.safe_load(y.read_text())
    said["subsystems"]["knowledge"] = name
    y.write_text(yaml.safe_dump(said, sort_keys=False))


# ------------------------------------------------------------------------------------------------ which part


class TestStandIn(KnowledgeContract):
    def make(self):
        return standin_knowledge.make(None)

    def teach(self, part, project, text):
        part.add(project, text)


def test_a_ticket_goes_through_with_somebody_elses_part(factory_root):
    use(factory_root, "standin_knowledge:make")
    line = Line(factory_root, {("dev", "implement"): [dev(SUB)]}, hold=())
    part = line.orch.knowledge
    projects.seed_default(line.con, line.f.spec)
    line.orch.knowledge.add("default", "subtract belongs in calc")
    key = drive_to_implement(line)
    assert line.orch.knowledge is part and part.ticks
    used = [c.inputs for c in line.harness.calls]
    assert any(i.get("house_rules") == ["Keep it small."] for i in used)
    assert any("ask about pilot-tasktracker first" in c for c in line.bot_comments(key))
    [pr] = line.githost.prs.values()
    assert "| known callers | pass" in pr["body"] and line.state(key) == "awaiting-review"
    assert not line.events("knowledge_error") and not line.events("records_error")


def test_a_ticket_goes_through_with_none(factory_root):
    use(factory_root, "off")
    line = Line(factory_root, {("dev", "implement"): [dev(SUB)]}, hold=())
    key = drive_to_implement(line)
    assert line.orch.knowledge is None and line.state(key) == "awaiting-review"
    seen = {k for c in line.harness.calls for k in c.inputs}
    assert not seen & {"knowledge", "system_map", "decisions"}
    [pr] = line.githost.prs.values()
    assert "known callers" not in pr["body"] and not line.events("knowledge_error")


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("nonsense", "is not builtin, off"),
        ("no_such_package:make", "can't be loaded"),
        ("standin_knowledge:nope", "has no function"),
    ],
)
def test_a_part_that_cannot_be_loaded_stops_the_factory(factory_root, name, why):
    use(factory_root, name)
    with pytest.raises(FactoryConfigError, match=why):
        load_factory(factory_root)


def test_a_part_with_something_missing_stops_the_line(factory_root):
    use(factory_root, "standin_knowledge:unfinished")
    with pytest.raises(knowledge_part.KnowledgeUnavailable):
        Line(factory_root)


def test_without_ours_its_commands_and_pages_say_so(factory_root, capsys):
    from fastapi.testclient import TestClient

    from swfactory.console.app import create_app

    use(factory_root, "off")
    for args in (["kb", "list"], ["map"], ["decision"], ["records", "component"]):
        with pytest.raises(SystemExit) as e:
            sys.exit(cli.main(["--root", str(factory_root), *args]))
        said = str(e.value.code) + str(capsys.readouterr())
        assert e.value.code and ("does not use the built-in knowledge" in said or "install swf-knowledge" in said)
    c = TestClient(create_app(factory_root))
    assert c.get("/api/knowledge").status_code == 404
    assert c.get("/api/auth/me").json()["parts"]["knowledge"] is False
    assert "confluence" not in {i["id"] for i in c.get("/api/integrations").json()["items"]}


# ------------------------------------------------------------------------------------------------ the move




def before(root) -> Path:
    """A factory whose knowledge is still in its own database, as every one was until now. Returns the database."""
    from swf_knowledge import decisions, documents
    from swf_knowledge import system_map as SM
    from swf_knowledge.detect import Facts
    from swf_knowledge.paths import Route
    from swf_knowledge.settings import Rag

    f = load_factory(root)
    con = db.connect(f.path(f.spec.paths.state_db))
    projects.seed_default(con, f.spec)
    con.execute("DELETE FROM control WHERE key = ?", (knowledge_part.ADOPT,))
    store = documents.Store(con, documents.make_embedder("hash"), Rag())
    for i in range(4):
        store.add(f"d{i}.md", f"# D{i}\n\nrefund number {i} takes {i} days".encode(), project="default")
    store.remove(1)
    store.remove(4)  # the highest number given out is one that is gone
    con.execute("UPDATE kb_docs SET project = NULL WHERE id = 2")
    store.put_page("default", "confluence", "7", 1, "Page", "https://x", b"<p>wiki words</p>")
    con.execute("INSERT INTO kb_spaces (project, space, status) VALUES ('default', 'ENG', 'ok')")
    SM.save(con, "pilot-tasktracker", "a" * 40, Facts(routes=[Route("GET", "/api/me", "a.py", 3)]), ["a.py"], 1.0)
    say = {"context": "The page asks every five seconds.", "by": "ann", "now": 1.0}
    old = decisions.propose(con, "default", title="Poll for now", **say)["id"]
    decisions.activate(con, "default", old, "bob", 2.0)
    new = decisions.propose(con, "default", title="Push instead", supersedes=old, **say)["id"]
    con.execute("UPDATE decisions SET supersedes = ? WHERE id = ?", (new, old))  # points at a later row
    con.close()
    return f.path(f.spec.paths.state_db)


def rows(path) -> dict:
    con = sqlite3.connect(path)
    out = {t: con.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in knowledge_part.ROWS.tables}
    out["seq"] = sorted(con.execute("SELECT name, seq FROM sqlite_sequence WHERE name LIKE 'kb_%'").fetchall())
    con.close()
    return out


def tables_of(path) -> set[str]:
    con = sqlite3.connect(path)
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


OPEN = """
import sys
from swfactory import db, knowledge_part
from swfactory.config import load_factory
f = load_factory(sys.argv[1])
con = db.connect(f.path(f.spec.paths.state_db))
"""
GO = "knowledge_part.builtin(f, con)\n"
DIE = "import os\ndie = lambda *a, **k: os._exit(9)\n"


def start(root, code):
    return subprocess.Popen([sys.executable, "-c", OPEN + code, str(root)], stderr=subprocess.PIPE, text=True)


def test_everything_moves_and_nothing_changes(knows, factory_root):
    state = before(factory_root)
    was = rows(state)
    assert all(was.values()) and dict(was["seq"])["kb_docs"] == 5
    f = load_factory(factory_root)
    con = db.connect(state)
    part = knowledge_part.builtin(f, con)
    home = state.with_suffix(".knowledge.db")
    assert rows(home) == was and not tables_of(state) & set(knowledge_part.ROWS.tables)
    assert not part.con.execute("PRAGMA foreign_key_check").fetchall()
    assert part.documents().add("new.md", b"a new one", project="default")["id"] == 6  # not 5 again
    [kept] = (state.parent / "backups").glob("*-before-knowledge-moved-*.db")
    assert rows(kept) == was and kept.stat().st_mode & 0o077 == 0
    # and later starts, of the same version, find nothing to do
    again = knowledge_part.builtin(f, db.connect(state))
    assert again.documents().count("default") == part.documents().count("default")
    assert len(list((state.parent / "backups").glob("*"))) == 1


@pytest.mark.parametrize(
    "at",
    [
        "from swfactory import moving\nmoving.back_up = die\n",
        "from swf_knowledge import tables\ntables.know = die\n",
        "real = db.set_control\n"
        "db.set_control = lambda c, k, v: die() if k == 'from-factory' else real(c, k, v)\n",
        "from swfactory import moving\nmoving._digest = die\n",
        "import sqlite3\ncon.set_authorizer(\n"
        "    lambda a, x, *_: die() if a == sqlite3.SQLITE_DROP_TABLE and x == 'map_repos' else sqlite3.SQLITE_OK)\n",
    ],
    ids=["backup", "before the copy", "before the mark", "before the check", "half the tables dropped"],
)
def test_killed_at_any_point_the_next_start_finishes_it(knows, factory_root, at):
    state = before(factory_root)
    was = rows(state)
    p = start(factory_root, DIE + at + GO)
    assert p.wait(60) == 9, p.stderr.read()
    assert rows(state) == was  # the old tables are whole until the very end
    p = start(factory_root, GO)
    assert p.wait(60) == 0, p.stderr.read()
    assert rows(state.with_suffix(".knowledge.db")) == was
    assert not tables_of(state) & set(knowledge_part.ROWS.tables)


def test_four_processes_that_start_at_once_move_it_once(knows, factory_root):
    state = before(factory_root)
    was = rows(state)
    for p in [start(factory_root, GO) for _ in range(4)]:
        assert p.wait(90) == 0, p.stderr.read()
    assert rows(state.with_suffix(".knowledge.db")) == was
    assert len(list((state.parent / "backups").glob("*"))) == 1


def test_when_the_two_differ_nothing_is_removed(knows, factory_root):
    """An older version of the factory ran after the copy and before the old tables went."""
    state = before(factory_root)
    p = start(factory_root, DIE + "from swfactory import moving\nmoving._digest = die\n" + GO)
    assert p.wait(60) == 9
    con = db.connect(state)
    con.execute("UPDATE decisions SET title = 'Changed since' WHERE id = 1")
    was = rows(state)
    with pytest.raises(knowledge_part.KnowledgeUnavailable, match="decisions"):
        knowledge_part.builtin(load_factory(factory_root), con)
    assert rows(state) == was


def test_off_leaves_what_was_stored_where_it_is(knows, factory_root):
    state = before(factory_root)
    was = rows(state)
    use(factory_root, "off")
    f, con = load_factory(factory_root), db.connect(state)
    assert knowledge_part.part(f, con) is None and rows(state) == was
    assert not state.with_suffix(".knowledge.db").exists()
    projects.create_project(con, "Other", "OTH", known_repos=set(f.spec.repos))
    projects.delete_project(con, "default")  # it still gives up what it had
    left = rows(state)
    assert not left["decisions"] and not left["kb_spaces"] and {r[1] for r in left["kb_docs"]} == {None}
    use(factory_root, "builtin")
    part = knowledge_part.builtin(load_factory(factory_root), db.connect(state))
    assert len(part.documents().unassigned()) == len(left["kb_docs"])


def test_the_backup_command_copies_both_databases(knows, factory_root, tmp_path, capsys):
    before(factory_root)
    assert not cli.main(["--root", str(factory_root), "kb", "list"])
    assert not cli.main(["--root", str(factory_root), "backup", "--to", str(tmp_path / "b")])
    names = {p.name for p in (tmp_path / "b").rglob("*.db")}
    assert any(n.endswith(".knowledge.db") for n in names) and len(names) >= 2, names


def test_what_the_part_records_reaches_the_factorys_events_once(knows, line):
    line.tick()
    db.event(line.kcon, None, "kb_sync_error", 5.0, error="boom")
    line.tick()
    line.tick()
    [e] = line.events("kb_sync_error")
    assert json.loads(e["detail"])["error"] == "boom" and e["at"] == 5.0
