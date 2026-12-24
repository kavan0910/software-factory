"""Regression tests for the fixes from the architecture review (docs: .lavish/software-factory-architecture.html).

Each test names the finding it covers (SEC-1, SEC-2, ...)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import KNOWS, SECURES, make_origin
from test_phase10 import lines, release_root  # noqa: F401 - fixtures

from swfactory.workspace import Workspace, WorkspaceError


def _plant_gitdir(wt: Path, marker: Path) -> Path:
    """What code running in the sandbox could do: point the worktree's .git at a git dir it controls, with a hook."""
    evil = wt / "evil-gitdir"
    subprocess.run(["git", "init", "-q", "--bare", str(evil)], check=True)
    hook = evil / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    (evil / "config").write_text((evil / "config").read_text() + f"[core]\n\tfsmonitor = touch {marker}.fsmonitor\n")
    (wt / ".git").write_text(f"gitdir: {evil}\n")
    return evil


# ---------------------------------------------------------------- SEC-1: host git never trusts the worktree's .git


def test_sec1_host_git_ignores_a_planted_gitdir(tmp_path):
    origin = make_origin(tmp_path)
    ws = Workspace(tmp_path / "factory-work")
    wt = ws.checkout("FACT-1", str(origin), "main")
    marker = tmp_path / "pwned"
    evil = _plant_gitdir(wt, marker)
    (wt / "calc" / "new.py").write_text("x = 1\n")

    sha = Workspace.commit(wt, "a change")

    assert sha, "the change is committed"
    assert not marker.exists() and not Path(f"{marker}.fsmonitor").exists(), "no code from the planted git dir ran"
    clone = ws.clone_dir(str(origin))
    branch_head = subprocess.run(
        ["git", "rev-parse", "factory/fact-1"], cwd=clone, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert branch_head == sha, "the commit landed in the factory's own clone"
    assert not list((evil / "objects").glob("??/*")), "nothing was written into the planted git dir"


def test_sec1_a_managed_worktree_without_a_trusted_gitdir_is_refused(tmp_path):
    stray = tmp_path / "factory-work" / "work" / "FACT-9"
    stray.mkdir(parents=True)
    (tmp_path / "factory-work" / "repos").mkdir()
    subprocess.run(["git", "init", "-q", str(stray)], check=True)  # a .git directory the factory never made
    with pytest.raises(WorkspaceError, match="trusted git dir"):
        Workspace.diff(stray)


# ---------------------------------------------------------------- SEC-2 / SEC-4: one path check, policy from main


def _edit(path, action="write", content="x", find=None):
    from swfactory.schemas import Edit

    return Edit(path=path, action=action, content=content, find=find)


@pytest.mark.parametrize("bad", ["e2e/../.github/workflows/x.yml", "/etc/passwd", "a\\b.py", "e2e/../../x"])
def test_sec2_paths_are_normalised_before_any_rule(tmp_path, bad):
    with pytest.raises(WorkspaceError, match="outside"):
        Workspace.apply(tmp_path, [_edit(bad)], [], False, scope="e2e")


def test_sec2_scope_reserved_and_sensitive_ignore_case(tmp_path):
    from swfactory.workspace import SensitivePathError

    reserved = {".factory": "the profile"}
    with pytest.raises(WorkspaceError, match="reserved"):
        Workspace.apply(tmp_path, [_edit(".FACTORY/profile.yaml")], [], False, reserved=reserved)
    with pytest.raises(WorkspaceError, match="outside e2e"):
        Workspace.apply(tmp_path, [_edit("tests/x.spec.ts")], [], False, scope="e2e")
    with pytest.raises(SensitivePathError):
        Workspace.apply(tmp_path, [_edit("Backend/Auth/k.py")], ["backend/auth/**"], False)
    assert Workspace.apply(tmp_path, [_edit("E2E/ok.spec.ts")], [], False, scope="e2e") == ["E2E/ok.spec.ts"]


def test_sec4_ci_definitions_are_always_sensitive(tmp_path):
    from swfactory.workspace import SensitivePathError

    with pytest.raises(SensitivePathError):
        Workspace.apply(tmp_path, [_edit(".github/workflows/ci.yml")], [], False)


def test_sec2_profile_comes_from_the_base_commit_not_the_worktree(tmp_path):
    from swfactory.profile import load_profile_at

    origin = make_origin(tmp_path)
    ws = Workspace(tmp_path / "factory-work")
    wt = ws.checkout("FACT-1", str(origin), "main")
    base = Workspace.shas(wt, "main")["base_sha"]
    before, digest = load_profile_at(wt, base)
    (wt / ".factory" / "profile.yaml").write_text("commands: {}\nsensitive_paths: []\n")  # rewritten in the sandbox
    after, digest2 = load_profile_at(wt, base)
    assert after.sensitive_paths == before.sensitive_paths and digest2 == digest


# ---------------------------------------------------------------- REL-2: a refused change leaves the tree untouched


def test_rel2_apply_writes_nothing_when_a_later_edit_fails(tmp_path):
    (tmp_path / "a.py").write_text("one\n")
    (tmp_path / "b.py").write_text("dup\ndup\n")
    with pytest.raises(WorkspaceError, match="exactly once"):
        Workspace.apply(
            tmp_path,
            [_edit("a.py", content="changed\n"), _edit("new.py"), _edit("b.py", "replace", "y", find="dup")],
            [],
            False,
        )
    assert (tmp_path / "a.py").read_text() == "one\n" and not (tmp_path / "new.py").exists()


def test_rel2_edits_to_one_file_apply_in_order(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    Workspace.apply(
        tmp_path, [_edit("a.py", "replace", "x = 2", find="x = 1"), _edit("a.py", "append", "y = 3\n")], [], False
    )
    assert (tmp_path / "a.py").read_text() == "x = 2\ny = 3\n"


# ---------------------------------------------------------------- SEC-3: only the creator or a listed approver


def _to_awaiting_approval(line):
    from test_orchestrator import ANSWERS

    key = line.ticket()
    line.tick()
    line.say(key, ANSWERS)
    line.tick()
    assert line.state(key) == "awaiting-approval"
    return key


def test_sec3_approve_from_someone_else_is_refused_and_answered(line):
    key = _to_awaiting_approval(line)
    line.say(key, "/approve", author="mallory")
    line.tick()
    assert line.state(key) == "awaiting-approval"
    assert line.events("approval_refused")
    assert any("was not applied" in b for b in line.bot_comments(key))
    line.say(key, "/approve")  # the creator
    line.tick()
    assert line.state(key) != "awaiting-approval"


def test_sec3_listed_approvers_may_approve(factory_root):
    import yaml
    from conftest import Line

    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["repos"]["pilot-tasktracker"]["approvers"] = ["bob"]
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    line = Line(factory_root)
    key = _to_awaiting_approval(line)
    line.say(key, "/approve", author="bob")
    line.tick()
    assert line.state(key) != "awaiting-approval" and not line.events("approval_refused")


def test_sec3_mcp_answer_cannot_approve(factory_root):
    import asyncio
    import json

    from mcp import Client

    from swfactory.mcp_server import build_server

    async def calls():
        async with Client(build_server(factory_root)) as c:
            made = json.loads(
                (await c.call_tool("start_ticket", {"title": "Export", "reporter": "alice"})).content[0].text
            )
            out = []
            for text in ("/approve", "/approve-plan", "/approve-mission", "/trust L2", "1. yes"):
                r = await c.call_tool("answer", {"key": made["key"], "text": text})
                out.append(json.loads(r.content[0].text))
            return out

    refused = asyncio.run(calls())
    assert [r["ok"] for r in refused] == [False, False, False, False, True]


# ---------------------------------------------------------------- LRN-1: the improver can't grade its own work


def test_lrn1_defaults_keep_scorers_out_of_reach_and_need_three_failures():
    from swfactory.config import SelfImprovementSpec

    si = SelfImprovementSpec()
    assert si.min_failures == 3
    assert not any(e.startswith("scorers") for e in si.editable) and si.factory_yaml_keys == ["models"]


def test_lrn1_factory_yaml_edits_outside_models_are_invalid(tmp_path):
    import yaml

    from swfactory.config import SelfImprovementSpec
    from swfactory.improver import _factory_yaml_problems

    src = tmp_path / "repo"
    (src / "factory").mkdir(parents=True)
    cfg = {"models": {"opus": "a"}, "budget_usd": {"hard": 30}, "harness": {"allow_real_calls": False}}
    (src / "factory" / "factory.yaml").write_text(yaml.safe_dump(cfg))
    run = lambda *a: subprocess.run(["git", *a], cwd=src, check=True, capture_output=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    run("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    si = SelfImprovementSpec()
    (src / "factory" / "factory.yaml").write_text(yaml.safe_dump(cfg | {"models": {"opus": "b"}}))
    assert _factory_yaml_problems(src, si) == []
    (src / "factory" / "factory.yaml").write_text(yaml.safe_dump(cfg | {"harness": {"allow_real_calls": True}}))
    assert _factory_yaml_problems(src, si) == ["factory.yaml: the improver may not change `harness`"]


# ---------------------------------------------------------------- REL-1: deploy the commit that was merged


def test_rel1_deploy_uses_the_merge_commit_even_when_main_moved_on(release_root, lines):  # noqa: F811
    import tempfile

    from test_phase9 import push_fix
    from test_phase10 import GOOD_DIV, div_change, release_line, to_review

    from swfactory.workspace import branch_for

    line = release_line(release_root, lines, lambda call: div_change(GOOD_DIV))
    key = to_review(line, "Add a div helper")
    with tempfile.TemporaryDirectory() as tmp:
        git = lambda *a: subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True, text=True)  # noqa: E731
        git("clone", "-q", str(line.origin), ".")
        git("fetch", "-q", "origin", branch_for(key))
        git("-c", "user.name=p", "-c", "user.email=p@p", "merge", "-q", "--no-ff", "-m", f"Merge {key}", "FETCH_HEAD")
        git("push", "-q", "origin", "main")
        merge_sha = git("rev-parse", "HEAD").stdout.strip()
    pr = next(p for p in line.githost.prs.values() if p["branch"] == branch_for(key))
    pr["review"], pr["state"], pr["merge_sha"] = "APPROVED", "MERGED", merge_sha
    push_fix(line, "\n# someone else's later change\n")  # main moves on before the release lane runs
    line.tick()
    rel = line.con.execute("SELECT * FROM releases WHERE ticket = ?", (key,)).fetchone()
    assert rel["sha"] == merge_sha


# ---------------------------------------------------------------- COST-1: one daily cap over every agent call


def test_cost1_daily_cap_pauses_the_line_not_a_ticket(make_line):
    from swfactory import db
    from swfactory.harness.base import RawResult, Usage

    line = make_line()
    real_run = line.harness.run

    def pricey(call, agent, model, prompt):
        r = real_run(call, agent, model, prompt)
        return RawResult(r.output, Usage(model.id, cost_usd=12.0), r.transcript)  # under any ticket's hard limit

    line.harness.run = pricey
    keys = [line.ticket(title=f"Ticket {i}") for i in range(6)]
    line.tick()
    spent = line.con.execute("SELECT SUM(cost_usd) FROM runs").fetchone()[0]
    assert db.get_control(line.con, "paused") == "1" and line.events("daily_budget_paused")
    assert 100 <= spent < 100 + 2 * 12  # stopped at the cap, not after every ticket ran
    assert all(line.state(k) != "over-budget" for k in keys)  # no ticket is blamed
    assert not line.events("handler_error")


# ---------------------------------------------------------------- REL-3: no mission with an unchecked milestone


def test_rel3_mission_without_sealed_checks_escalates_instead_of_starting(factory_root):
    from conftest import Line
    from test_phase9 import ticks

    line = Line(factory_root, hold=())  # the default scripted QA writes no sealed scenarios
    key = line.ticket("Add sub, mul and div to calc", "This is a new service for arithmetic: sub, mul and div.")
    line.tick()
    assert line.state(key) == "awaiting-mission-approval"
    line.say(key, "/approve-mission")
    ticks(line, 2)
    assert line.state(key) == "escalated"
    assert any("no end-to-end check" in b for b in line.bot_comments(key))
    assert not line.con.execute("SELECT 1 FROM tickets WHERE key != ?", (key,)).fetchone()  # no child was filed


# ---------------------------------------------------------------- SEC-5: the console serves loopback names only


def test_sec5_console_refuses_a_foreign_host_header(factory_root):
    from fastapi.testclient import TestClient

    from swfactory.console.app import create_app

    api = TestClient(create_app(factory_root))
    assert api.get("/api/blueprint").status_code == 200
    assert api.get("/api/blueprint", headers={"host": "evil.example"}).status_code == 400
    assert api.get("/api/blueprint", headers={"host": "127.0.0.1:8787"}).status_code == 200


# ---------------------------------------------------------------- staging names are per instance


def test_docker_staging_names_carry_the_instance(tmp_path, monkeypatch):
    from swfactory import release
    from swfactory.profile import ReleaseProfile

    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def fake_sh(self, *args, timeout=1200, check=True):
        calls.append(args)
        return Done()

    monkeypatch.setattr(release.DockerStaging, "_sh", fake_sh)
    monkeypatch.setattr(release, "wait_healthy", lambda url, s: True)
    prof = ReleaseProfile.model_validate({"health": "/h", "docker": {"dockerfile": "Dockerfile", "port": 8000}})
    a = release.DockerStaging("aaaa1111").start(3, tmp_path, prof, tmp_path)
    b = release.DockerStaging("bbbb2222").start(3, tmp_path, prof, tmp_path)
    assert a.ref == "factory-release-aaaa1111-3" and b.ref == "factory-release-bbbb2222-3"
    removed = [c[3] for c in calls if c[:3] == ("docker", "rm", "-f")]
    assert removed == ["factory-release-aaaa1111-3", "factory-release-bbbb2222-3"]  # never the other's container


def test_rel3_after_escalating_a_resumed_mission_is_sealed_afresh(factory_root):
    from conftest import Line
    from test_phase9 import ticks

    sealed = {"on": False}

    def qa_seal(call):  # nothing the first time; one check per milestone after the person revised the mission
        ms = call.inputs.get("milestones") or []
        if not sealed["on"]:
            return {"scenarios": []}
        return {
            "scenarios": [
                {
                    "criterion": m["criterion"],
                    "name": f"test_m{m['criterion']}.py",
                    "content": "def test_ok():\n    pass\n",
                }
                for m in ms
            ]
        }

    line = Line(factory_root, {("qa", "seal"): qa_seal}, hold=())
    key = line.ticket("Add sub, mul and div to calc", "This is a new service for arithmetic: sub, mul and div.")
    line.tick()
    line.say(key, "/approve-mission")
    ticks(line, 2)
    assert line.state(key) == "escalated"
    sealed["on"] = True
    line.orch.resume(key)
    ticks(line, 2)
    assert line.state(key) == "awaiting-mission-approval"
    line.say(key, "/approve-mission")
    ticks(line, 2)
    assert line.state(key) == "mission"


def test_lrn1_blueprint_structure_is_out_of_the_improvers_reach(tmp_path):
    import yaml

    from swfactory.config import SelfImprovementSpec
    from swfactory.improver import _blueprint_problems

    src = tmp_path / "repo"
    (src / "factory" / "stages").mkdir(parents=True)
    bp = {
        "version": 1,
        "start": "a",
        "states": {"a": {"handler": "x", "desc": "first"}, "b": {"human": True, "desc": "gate"}},
        "transitions": [{"from": "a", "to": "b"}],
        "policies": {"rework": {"max_loops": 3}},
    }
    f = src / "factory" / "stages" / "blueprint.yaml"
    f.write_text(yaml.safe_dump(bp))
    run = lambda *a: subprocess.run(["git", *a], cwd=src, check=True, capture_output=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    run("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    si = SelfImprovementSpec()
    reworded = yaml.safe_load(yaml.safe_dump(bp))
    reworded["states"]["a"]["desc"] = "clearer"
    f.write_text(yaml.safe_dump(reworded))
    assert _blueprint_problems(src, si) == []
    ungated = yaml.safe_load(yaml.safe_dump(bp))
    ungated["states"]["b"]["human"] = False
    ungated["policies"]["rework"]["max_loops"] = 9
    f.write_text(yaml.safe_dump(ungated))
    problems = _blueprint_problems(src, si)
    assert any("policies" in p for p in problems) and any("state `b`" in p for p in problems)


def test_cost1_the_daily_cap_can_be_raised_without_a_restart(make_line):
    from swfactory import db
    from swfactory.harness.base import RawResult, Usage

    line = make_line()
    real_run = line.harness.run
    line.harness.run = lambda c, a, m, p: RawResult(real_run(c, a, m, p).output, Usage(m.id, cost_usd=12.0), [])
    for i in range(6):
        line.ticket(title=f"Ticket {i}")
    line.tick()
    assert db.get_control(line.con, "paused") == "1"
    runs_at_cap = line.con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    db.set_control(line.con, "budget_daily", "1000")  # what `factory budget --daily 1000` writes
    db.set_control(line.con, "paused", "0")  # `factory resume`
    line.tick()
    assert line.con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] > runs_at_cap
    assert len(line.events("daily_budget_paused")) == 1


def test_rel5_budget_command_raises_one_tickets_hard_budget(factory_root, capsys):
    from test_cli import run

    run(factory_root, "tracker", "create", "--title", "Filter tasks", "--reporter", "alice", "--assign")
    run(factory_root, "tick")
    capsys.readouterr()
    code, out = run(factory_root, "budget", "FACT-1", "--add", "10", capsys=capsys)
    assert code == 0 and "hard budget $40" in out
    code, out = run(factory_root, "budget", "--daily", "250", capsys=capsys)
    assert code == 0 and "daily cap set to $250" in out


def test_rel5_resume_here_restarts_where_it_escalated_with_fresh_loops(line):
    key = _to_awaiting_approval(line)
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "implement"  # the line fixture holds tickets here
    line.orch.set_flags(line.orch.ticket(key), rework=3)
    line.orch.transition(line.orch.ticket(key), "escalated", why="3 failed loops")
    assert line.orch.resume(key, here=True) == "implement"
    assert line.orch.ticket(key).flags.get("rework") == 0


def test_rel2_a_failed_transition_leaves_no_half_written_state(line, monkeypatch):
    key = line.ticket()
    line.tick()
    before = line.orch.ticket(key).state
    n = line.con.execute("SELECT COUNT(*) FROM transitions").fetchone()[0]
    real = line.orch.set_flags

    def boom(*a, **kw):
        raise RuntimeError("crash between the state and its audit row")

    monkeypatch.setattr(line.orch, "set_flags", boom)
    with pytest.raises(RuntimeError):
        line.orch.transition(line.orch.ticket(key), "blocked", why="test")  # global moves write flags too
    monkeypatch.setattr(line.orch, "set_flags", real)
    assert line.orch.ticket(key).state == before
    assert line.con.execute("SELECT COUNT(*) FROM transitions").fetchone()[0] == n


def test_sec7_local_runner_does_not_pass_host_secrets(tmp_path, monkeypatch):
    from swfactory.runner import LocalRunner

    monkeypatch.setenv("GITHUB_TOKEN", "ghp_should_never_reach_agent_code")
    r = LocalRunner()
    r.prepare("T", tmp_path)
    out = r.run("T", "env").stdout
    assert "ghp_should_never_reach_agent_code" not in out and "PATH=" in out


def test_sec5_console_writes_need_the_session_cookie(factory_root):
    from fastapi.testclient import TestClient

    from swfactory.console.app import create_app

    fresh = TestClient(create_app(factory_root))
    assert fresh.post("/api/line/pause", headers={"X-Factory": "1"}).status_code == 403  # no cookie yet
    fresh.get("/api/blueprint")  # loading the console sets it
    assert fresh.post("/api/line/pause", headers={"X-Factory": "1"}).status_code != 403


# ---------------------------------------------------------------- REL-4: schema migrations


def test_rel4_migrations_run_once_in_order(tmp_path, monkeypatch):
    from swfactory import db

    path = tmp_path / "state.db"
    con = db.connect(path)
    latest = max([db.BASELINE, *db.MIGRATIONS])
    assert con.execute("PRAGMA user_version").fetchone()[0] == latest  # a new DB gets every migration
    con.close()
    ran = []

    def add_note(c):
        ran.append(latest + 1)
        c.execute("ALTER TABLE tickets ADD COLUMN note TEXT")

    monkeypatch.setitem(db.MIGRATIONS, latest + 1, add_note)
    monkeypatch.setitem(db.MIGRATIONS, latest + 2, lambda c: ran.append(latest + 2))
    con = db.connect(path)
    assert ran == [latest + 1, latest + 2] and con.execute("PRAGMA user_version").fetchone()[0] == latest + 2
    con.close()
    db.connect(path).close()
    assert ran == [latest + 1, latest + 2]  # never twice


def test_rel4_an_existing_database_without_a_version_is_the_baseline(tmp_path):
    import sqlite3

    from swfactory import db

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA)  # what a factory made before migrations existed: user_version 0
    old.close()
    con = db.connect(path)
    assert "approved_by" in {r[1] for r in con.execute("PRAGMA table_info(lessons)")}
    assert con.execute("PRAGMA user_version").fetchone()[0] == max([db.BASELINE, *db.MIGRATIONS])


def test_ops2_backup_copies_every_database(factory_root, tmp_path, capsys):
    import sqlite3

    from test_cli import run

    run(factory_root, "tracker", "create", "--title", "Filter tasks", "--reporter", "alice", "--assign")
    run(factory_root, "tick")
    code, out = run(factory_root, "backup", "--to", str(tmp_path / "bk"), capsys=capsys)
    assert code == 0
    [snap] = list((tmp_path / "bk").iterdir())
    dbs = {p.name for p in snap.iterdir()}
    own = {n for n, here in (("factory.knowledge.db", KNOWS), ("factory.security.db", SECURES)) if here}
    assert dbs == {"factory.db", "tracker.db"} | own
    state = snap / "factory.db"
    assert sqlite3.connect(state).execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 1


# ---------------------------------------------------------------- SEC-6 / LRN-4: lessons


def _lessons():
    from swfactory import db
    from swfactory.config import LessonsSpec
    from swfactory.lessons import Lessons

    con = db.connect(":memory:")
    for key, creator in (("FACT-1", "alice"), ("FACT-2", "bob")):
        con.execute(
            "INSERT INTO tickets (key, title, description, creator, repo, work_type, state, created_at, updated_at,"
            " state_since) VALUES (?, 't', 'd', ?, 'r', 'small feature', 'done', 0, 0, 0)",
            (key, creator),
        )
    return con, Lessons(con, LessonsSpec())


def test_sec6_a_factory_wide_lesson_reaches_others_only_once_a_person_approves_it(monkeypatch):
    con, ls = _lessons()
    lid, _ = ls.add("Always paginate list endpoints", "plan", 0, source_ticket="FACT-1", status="live")
    q = dict(agent="lead", now=1, repo="r")
    assert [x["id"] for x in ls.retrieve("paginate list endpoints", ticket="FACT-1", creator="alice", **q)] == [lid]
    assert ls.retrieve("paginate list endpoints", ticket="FACT-2", creator="bob", **q) == []
    ls.approve(lid, "operator", 2)
    assert [x["id"] for x in ls.retrieve("paginate list endpoints", ticket="FACT-2", creator="bob", **q)] == [lid]


def test_lrn4_a_lesson_that_helped_once_still_retires_when_it_stops_helping():
    con, ls = _lessons()
    lid, _ = ls.add("x", "plan", 0, creator="alice", status="live")
    con.execute("UPDATE lessons SET helped = 1, unhelpful = 4 WHERE id = ?", (lid,))
    con.execute("INSERT INTO lesson_uses (lesson_id, ticket, agent, at) VALUES (?, 'FACT-1', 'lead', 0)", (lid,))
    out = ls.settle("FACT-1", set(), 1)  # 1 of 6 helped: below the 20% floor after 5 unhelpful uses
    assert out["retired"] == [lid]


def test_lrn2_promotion_needs_enough_evidence_not_a_lucky_streak():
    from swfactory.clarify import wilson_lower

    assert wilson_lower(4, 4, 1.5) < 0.8  # four hits in four is not yet 80% evidence
    assert wilson_lower(24, 24, 1.5) >= 0.9  # a full window of hits is
    assert wilson_lower(3, 4, 0) == 0.75  # z=0 turns it off


def test_lrn3_review_rework_on_a_trust_approved_plan_demotes(build_line):
    from test_build import SUB, dev, drive_to_implement

    from swfactory import trust

    line = build_line(
        {
            ("dev", "implement"): [
                dev(SUB),
                {"edits": [{"path": "calc/__init__.py", "action": "append", "content": "\n# reviewed\n"}]},
            ]
        }
    )
    key = drive_to_implement(line)
    trust.override(line.con, "alice", "pilot-tasktracker", "L1", 0, line.f.spec.trust, by="alice")
    line.orch.set_flags(line.orch.ticket(key), plan_trusted="L1 veto window (2h) passed")
    pr = line.githost.prs[1]
    pr["review"], pr["comments"] = "CHANGES_REQUESTED", ["This is not what the plan should have been."]
    line.tick()
    level = trust.get(line.con, "alice", "pilot-tasktracker", line.f.spec.trust, line.clock())["level"]
    assert level == "L0"


# ---------------------------------------------------------------- OPS-1: redaction and retention


def test_ops1_run_records_are_redacted(make_line):
    fake_key = "ghp_" + "A1b2C3d4" * 5
    line = make_line()
    key = line.ticket(desc=f"The token {fake_key} keeps failing in CI.")
    line.tick()
    runs = line.f.path(line.f.spec.paths.runs) / key
    written = "".join(p.read_text() for p in runs.rglob("*") if p.is_file())
    assert written and fake_key not in written and "[SECRET_1]" in written  # the input guardrail masks it first


def test_ops1_prune_is_a_dry_run_unless_applied_and_keeps_benchmark_tickets(make_line):
    from swfactory.retention import prune

    line = make_line()
    for title in ("One", "Two"):
        line.ticket(title=title)
    line.tick()
    runs = line.f.path(line.f.spec.paths.runs)
    line.con.execute("UPDATE runs SET started_at = 0")  # everything is old
    line.con.execute(
        "INSERT INTO improvements (scorer, tickets_json, title, status, detail, at)"
        " VALUES ('v', ?, 't', 'open', '', 0)",
        ('["FACT-2"]',),
    )
    dry = prune(line.con, runs, line.f.root, 90, line.clock(), apply=False)
    assert dry["runs"] > 0 and (runs / "FACT-1").exists()
    done = prune(line.con, runs, line.f.root, 90, line.clock(), apply=True)
    assert done["runs"] == dry["runs"] and done["protected"] > 0
    # agent run folders go; the ticket's own artifacts (spec, sealed predictions, report) are small and stay
    assert not any((runs / "FACT-1" / "pm").rglob("*.json")) and any((runs / "FACT-2" / "pm").rglob("*.json"))


def test_perf1_tracker_comments_are_read_once_per_ticket_state_per_tick(line, monkeypatch):
    keys = [line.ticket(title=f"T{i}") for i in range(3)]
    line.tick()
    calls = []
    real = line.tracker.comments
    monkeypatch.setattr(line.tracker, "comments", lambda k, **kw: (calls.append(k), real(k, **kw))[1])
    line.tick()  # every ticket waits on its creator: nothing new to read
    assert sorted(set(calls)) == sorted(keys) and len(calls) == len(keys)


# ---------------------------------------------------------------- SCL-1: workers


def _file_line(factory_root, concurrency):
    import yaml

    from swfactory import db
    from swfactory.config import load_factory
    from swfactory.harness.fake import FakeHarness
    from swfactory.orchestrator import Orchestrator
    from swfactory.runner import LocalRunner
    from swfactory.tracker.local import LocalTracker

    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["concurrency"] = concurrency
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    f = load_factory(factory_root)
    path = f.path(f.spec.paths.state_db)
    tdb = f.path(f.spec.paths.tracker_db)
    harness = FakeHarness()

    def make():
        return Orchestrator(
            f, db.connect(path), LocalTracker(tdb, bot=f.spec.tracker.bot), harness, runner=LocalRunner()
        )

    orch = make()
    orch.spawn = make
    return f, orch, LocalTracker(tdb, bot=f.spec.tracker.bot)


def test_scl1_workers_advance_tickets_in_parallel(factory_root, monkeypatch):
    import time as _t

    from swfactory.orchestrator import Orchestrator

    f, orch, tr = _file_line(factory_root, 2)
    for i in range(2):
        tr.create("FACT", f"Ticket {i}", "d", "alice", "Story", assignee=f.spec.tracker.bot)
    orch.tick()  # intake
    seen = []

    def slow(self, key, delay=0):
        seen.append(key)
        _t.sleep(1.0)
        return 0

    monkeypatch.setattr(Orchestrator, "advance", slow)
    t0 = _t.monotonic()
    orch.tick()
    assert sorted(seen) == ["FACT-1", "FACT-2"] and _t.monotonic() - t0 < 1.8  # both at once, not one after another


def test_scl1_a_claimed_ticket_is_skipped_until_its_claim_expires(factory_root, monkeypatch):
    import time as _t

    from swfactory import db
    from swfactory.orchestrator import Orchestrator

    f, orch, tr = _file_line(factory_root, 2)
    for i in range(2):
        tr.create("FACT", f"Ticket {i}", "d", "alice", "Story", assignee=f.spec.tracker.bot)
    orch.tick()
    seen = []
    monkeypatch.setattr(Orchestrator, "advance", lambda self, key, delay=0: seen.append(key) or 0)
    db.set_control(orch.con, "lease:ticket:FACT-1", f"crashed-worker#0|{_t.time() + 600}")  # still held
    orch.tick()
    assert seen == ["FACT-2"]
    db.set_control(orch.con, "lease:ticket:FACT-1", f"crashed-worker#0|{_t.time() - 1}")  # its worker died long ago
    seen.clear()
    orch.tick()
    assert sorted(seen) == ["FACT-1", "FACT-2"]


# ---------------------------------------------------------------- MNT-1: flags are described, budgets agree


def test_mnt1_every_flag_the_code_uses_is_described():
    import re

    from swfactory.orchestrator import TicketFlags

    src = Path(__file__).resolve().parents[1] / "src" / "swfactory"
    used = set()
    for p in src.glob("*.py"):
        text = p.read_text()
        used |= set(re.findall(r'flags\.get\("([a-z_]+)"', text)) | set(re.findall(r'flags\["([a-z_]+)"\]', text))
        for call in re.findall(r"set_flags\(([^)]*)", text):
            used |= {k for k in re.findall(r"\b([a-z_]+)=", call)}
    missing = used - set(TicketFlags.__annotations__) - {"t", "key"}
    assert not missing, f"add these to TicketFlags: {sorted(missing)}"


def test_mnt1_validate_refuses_two_budgets_that_disagree(factory_root):
    import yaml

    from swfactory.config import validate

    bp = factory_root / "stages" / "blueprint.yaml"
    data = yaml.safe_load(bp.read_text())
    data["policies"]["budget_usd"]["hard"] = 99
    bp.write_text(yaml.safe_dump(data, sort_keys=False))
    assert any("differs from factory.yaml" in p for p in validate(factory_root))
