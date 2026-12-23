"""The system map, the decisions and the impact check on the line, with two real repos: `pilot-tasktracker` serves an
API and `web-app` calls it. A third repo, `zebra-app`, is in another project and must never be named in the first."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest
import yaml
from conftest import Line
from test_build import ANSWER_ALL, DESC, SUB, TITLE, dev
from test_knowledge_detect import commit

from swfactory import db, extras, projects, trust
from swfactory.knowledge import decisions as D
from swfactory.knowledge import system_map as SM
from swfactory.schemas import Plan

API = (
    "from fastapi import FastAPI\nfrom pydantic import BaseModel\napp = FastAPI()\nclass Out(BaseModel):\n    id: int\n"
    "    title: str\n@app.get('/api/tasks/{task_id}')\ndef one(task_id: int) -> Out: ...\n"
    "@app.get('/api/stats')\ndef stats(): ...\n@app.get('/api/hidden')\ndef hidden(): ...\n"
)
ONE = "@app.get('/api/tasks/{task_id}')\ndef one(task_id: int) -> Out: ...\n"
PROFILE = "name: web\ncommands:\n  install: {}\n  test: {unit: 'true'}\n"
CONTRACT = PROFILE + "  contract: python3 check.py\n"
CHECK = (  # a consumer's own idea of the API: the service's code must still have the field it reads
    "import os, pathlib, sys\n"
    "text = pathlib.Path(os.environ['FACTORY_PROVIDER_DIR'], 'calc/__init__.py').read_text()\n"
    "sys.exit(0 if 'def add' in text and not pathlib.Path('broken').exists() else 'add is gone from the service')\n"
)


def change(repo, files: dict[str, str | None]) -> None:
    """Commit to a bare origin through a clone of it."""
    work = repo.parent / f"{repo.stem}-work"
    if not work.exists():
        subprocess.run(["git", "clone", "-q", str(repo), str(work)], check=True, capture_output=True)
    for gone in (k for k, v in files.items() if v is None):
        (work / gone).unlink()
    commit(work, {k: v for k, v in files.items() if v is not None})
    subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], cwd=work, check=True, capture_output=True)


def bare(tmp_path, name: str, files) -> object:
    commit(tmp_path / f"{name}-src", files)
    to = tmp_path / f"{name}.git"
    subprocess.run(["git", "clone", "-q", "--bare", tmp_path / f"{name}-src", to], check=True, capture_output=True)
    return to


@pytest.fixture
def world(factory_root, tmp_path):
    """make(script, web=…, zebra=…) -> a line on three repos in two projects, its map read."""

    def make(script=None, web=None, zebra=None, hold=(), known=True):
        cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
        origin = tmp_path / "origin.git"
        change(origin, {"service/main.py": API, "server.py": None})  # it serves with http.server, which is not read
        repos = {
            "web-app": {"src/api.ts": "fetch(`/api/tasks/${id}`);\nfetch(where);\n", **(web or {})},
            "zebra-app": {"private/spy.ts": "fetch('/api/hidden');\n", **(zebra or {})},
        }
        for name, files in repos.items():
            files.setdefault(".factory/profile.yaml", PROFILE)
            cfg["repos"][name] = {"url": str(bare(tmp_path, name, files)), "default_branch": "main"}
        (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
        line = Line(factory_root, script, hold=hold)
        all_ = set(line.f.spec.repos)
        projects.delete_project(line.con, "default")  # which has every repo
        projects.create_project(line.con, "Tasks", "FACT", repos=["pilot-tasktracker", "web-app"], known_repos=all_)
        projects.create_project(line.con, "Hush", "HUSH", repos=["pilot-tasktracker", "zebra-app"], known_repos=all_)
        if known:
            SM.tick(line.orch)
            assert not line.events("system_map_error"), [tuple(e) for e in line.events("system_map_error")]
        return line

    return make


def drive(line) -> str:
    key = line.ticket(title=TITLE, desc=DESC)
    for reply in (None, ANSWER_ALL, "/approve", "/approve-plan"):
        if reply:
            line.say(key, reply)
        line.tick()
    return key


def edit(find: str, content: str = "", path="service/main.py") -> dict:
    d = dev(SUB)
    return {**d, "edits": [*d["edits"], {"path": path, "action": "replace", "find": find, "content": content}]}


def plan(**more) -> dict:
    step = {"id": "S1", "title": "do it", "owner": "dev", "files": ["service/main.py"], "criteria": [1]}
    return {"size": "S", "subtasks": [step], **more}


def everything(line) -> str:
    """All a person of the first project, or anyone who reads the pull request, may come to see."""
    rows = [
        tuple(r) for t in ("tickets", "events", "artifacts") for r in line.con.execute(f"SELECT * FROM {t}").fetchall()
    ]
    said = [c for r in line.con.execute("SELECT key FROM tickets") for c in line.bot_comments(r["key"])]
    calls = [c.inputs for c in line.harness.calls]
    kept = [r for r in rows if "system_map" not in r]  # the operator's own log says which repo was read
    return json.dumps([kept, said, calls, list(line.githost.prs.values())], default=str)


# ------------------------------------------------------------------------------------------------ the map


def test_the_map_is_read_when_main_moves_and_not_before(world):
    line = world()
    rows = lambda: {r["repo"]: r["scanned_at"] for r in line.con.execute("SELECT * FROM map_repos")}  # noqa: E731
    first = rows()
    assert set(first) == {"pilot-tasktracker", "web-app", "zebra-app"}
    assert SM.due(line.con, line.f, line.clock()) == []
    line.clock.advance(1)
    SM.tick(line.orch)
    assert rows() == first  # looked at, and nothing had moved
    change(line.origin, {"service/new.py": "from fastapi import FastAPI\na = FastAPI()\n@a.get('/n')\ndef n(): ...\n"})
    line.clock.advance(1)
    SM.tick(line.orch)
    assert rows()["pilot-tasktracker"] > first["pilot-tasktracker"] and rows()["web-app"] == first["web-app"]
    assert SM.Scope(line.con, "tasks").who_uses("GET /n")["served_by"]


def test_a_repo_that_cannot_be_read_keeps_what_was_known_and_says_so_once(world):
    line = world()
    line.origin.rename(line.origin.with_suffix(".gone"))
    for _ in range(3):
        line.clock.advance(1)
        SM.tick(line.orch)
    assert len(line.events("system_map_error")) == 1
    scope = SM.Scope(line.con, "tasks")
    assert scope.who_uses("/api/stats")["served_by"] and any("was last read at" in x for x in scope.not_known())


def test_the_line_goes_on_when_the_map_breaks(world, monkeypatch):
    line = world(known=False)
    monkeypatch.setattr(SM, "due", lambda *a: 1 / 0)
    key = line.ticket()
    line.tick()
    assert line.state(key) == "awaiting-creator" and line.events("system_map_error")


def test_declarations_win_and_say_that_they_are_declarations(world):
    say = "purpose: The web app\nowner: team-web\ndepends_on: [zebra-app, Stripe]\ncalls: ['GET /api/stats']\n"
    line = world(web={".factory/system.yaml": say + "not_calls: ['GET /api/tasks/{id}']\n"})
    view = SM.Scope(line.con, "tasks").view()
    web = next(c for c in view["components"] if c["repo"] == "web-app")
    how = web["sources"]
    assert (web["purpose"], how["purpose"], how["kind"]) == ("The web app", "declared", "detected")
    assert web["depends_on"] == [
        {"name": SM.OUTSIDE, "source": "declared"},
        {"name": "Stripe", "source": "declared"},
    ]
    [use] = [u for u in view["uses"] if u["caller"] == "web-app"]
    assert (use["op"], use["source"]) == ("GET /api/stats", "declared")


def test_a_project_sees_only_its_own_repos(world):
    line = world()
    tasks, hush = SM.Scope(line.con, "tasks"), SM.Scope(line.con, "hush")
    [use] = tasks.who_uses("GET /api/tasks/{id}")["callers"]
    assert (use["caller"], use["file"], use["line"]) == ("web-app", "src/api.ts", 1) and use["sha"]
    [use] = tasks.who_uses("/api/hidden")["callers"]
    assert use["caller"] == SM.OUTSIDE and not use["file"] and not use["sha"]
    assert "zebra" not in json.dumps(tasks.view()) and "spy" not in json.dumps(tasks.view())
    assert "web-app" not in json.dumps(hush.view()) and "zebra-app" in json.dumps(hush.view())
    nobody = SM.Scope(line.con, None, "pilot-tasktracker").view()  # a ticket in no project sees its own repo
    assert [c["repo"] for c in nobody["components"]] == ["pilot-tasktracker"]
    assert "web-app" not in json.dumps(nobody) and "zebra" not in json.dumps(nobody)


def test_the_same_address_in_an_unrelated_project_is_not_a_caller():
    con = db.connect(":memory:")
    from swfactory.knowledge.detect import Facts
    from swfactory.knowledge.paths import Call, Route

    for name, facts in {
        "api": Facts(routes=[Route("GET", "/api/me", "a.py")]),
        "web": Facts(calls=[Call("GET", "/api/me", "w.ts")]),
        "other-api": Facts(routes=[Route("GET", "/api/me", "o.py")]),
        "other-web": Facts(calls=[Call("GET", "/api/me", "p.ts")]),
    }.items():  # fmt: skip
        SM.save(con, name, "a" * 40, facts, [], 1.0)
    for i, pair in enumerate((["api", "web"], ["other-api", "other-web"])):
        projects.create_project(con, f"P{i}", f"P{i}X", repos=pair, known_repos=set(pair))
    assert [u["caller"] for u in SM.Scope(con, "p0").uses()] == ["web"]


# ------------------------------------------------------------------------------------------------ what agents are told


def test_the_lead_gets_the_files_and_the_map_even_with_one_repo(line):
    SM.tick(line.orch)
    key = line.ticket(title=TITLE, desc=DESC)
    for reply in (None, ANSWER_ALL, "/approve"):
        if reply:
            line.say(key, reply)
        line.tick()
    by = {(c.role, c.stage): c.inputs for c in line.harness.calls}
    files = by["lead", "plan"]["system_map"]["files"]
    assert files[0].startswith("calc/") and "tests/test_calc.py" in files  # nearest the ticket's words first
    assert any("http.server" in x for x in by["lead", "plan"]["system_map"]["not_known"])
    assert "files" not in by["tpm", "clarify"]["system_map"] and "system_map" not in by["pm", "clarify"]
    assert all("decisions" not in c.inputs for c in line.harness.calls)  # nothing to say, so nothing is said


def test_what_an_agent_gets_is_bounded_and_counts_the_rest(line):
    from swfactory.knowledge.detect import Facts
    from swfactory.knowledge.line import map_input
    from swfactory.knowledge.paths import Route

    routes = [Route("GET", f"/api/thing{i}/{{id}}", f"src/things/file{i}.py") for i in range(900)]
    routes.append(Route("GET", "/api/reminders", "src/reminders.py"))
    files = [f"src/things/file{i}.py" for i in range(5000)] + ["src/reminders.py", "logo.png"]
    SM.save(line.con, "pilot-tasktracker", "b" * 40, Facts(routes=routes), files, 1.0)
    scope = SM.Scope(line.con, None, "pilot-tasktracker")
    got = map_input(scope, "pilot-tasktracker", "snooze a reminder", 9000, files)
    assert len(json.dumps(got)) < 10_000
    assert got["files"][0] == "src/reminders.py" and got["routes"][0].startswith("GET /api/reminders")
    assert got["files_left_out"] == len(files) - len(got["files"]) and got["routes_left_out"] > 0


def test_no_agent_is_told_of_the_other_project(world):
    line = world()
    drive(line)
    told = json.dumps([c.inputs for c in line.harness.calls])
    assert "web-app" in told and "zebra" not in told and "spy" not in told and SM.OUTSIDE in told


# ------------------------------------------------------------------------------------------------ decisions

STOPGAP = {
    "title": "Tasks are read straight from the table", "context": "Handlers query the tasks table themselves.",
    "temporary": True, "target": "All reads go through TaskStore.", "review_by": "2027-06-30",
}  # fmt: skip


def decide(line, project="tasks", activate=True, **more) -> int:
    d = D.propose(line.con, project, by="dana", now=line.clock(), **{**STOPGAP, **more})
    if activate:
        D.activate(line.con, project, d["id"], "dana", line.clock())
    return d["id"]


def to_plan(line, preapproved=False) -> str:
    key = line.ticket(title=TITLE, desc=DESC)
    line.tick()
    if preapproved:
        line.orch.set_flags(line.orch.ticket(key), preapproved="the chore lane")
    line.say(key, ANSWER_ALL)
    line.tick()
    if not preapproved:
        line.say(key, "/approve")
    line.tick()
    return key


@pytest.mark.parametrize("how", ["L1", "L2", "preapproved"])
@pytest.mark.parametrize("answer", ["follow", "move", None])
def test_a_plan_on_a_temporary_design_waits_for_a_person(world, how, answer):
    said = [{"decision": 1, "answer": answer, "why": "The store is not ready"}] if answer else []
    line = world({("lead", "plan"): [plan(decisions=said)]}, hold=("implement",))
    decide(line, paths=["service/**"])
    if how != "preapproved":
        trust.set_level(line.con, "alice", "pilot-tasktracker", how, "test", line.clock(), line.f.spec.trust)
    key = to_plan(line, how == "preapproved")
    line.clock.advance(3)  # past the L1 veto window
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"
    note = next(c for c in line.bot_comments(key) if "Needs your decision" in c)
    for part in (
        'Decision 1, "Tasks are read straight', "The code today: Handlers query the tasks table themselves.",
        "The goal: All reads go through TaskStore.", "Continue on the temporary design, or refactor to the goal first?",
    ):  # fmt: skip
        assert part in note
    advice = {"follow": "keep building on it for now. The store is not ready.", "move": "move to the goal in this"}
    assert advice.get(answer, "does not say which") in note
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "implement"


def test_a_plan_that_touches_no_decision_is_not_held(world):
    said = [{"decision": 99, "answer": "move", "why": "?"}]
    line = world({("lead", "plan"): [plan(decisions=said)]}, hold=("implement",))
    decide(line, paths=["web/**"])
    decide(line, repo="web-app")
    decide(line, project="hush")  # the same repo, another project's decision: not even hinted at
    decide(line, activate=False)  # only proposed
    retired = decide(line)
    D.retire(line.con, "tasks", retired, "dana", line.clock())
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L2", "test", line.clock(), line.f.spec.trust)
    key = to_plan(line)
    assert line.state(key) == "implement"


def matched(files, paths, owner="dev") -> bool:
    p = Plan.model_validate(plan(subtasks=[{"id": "S1", "title": "x", "owner": owner, "files": files}]))
    return D.touches({"paths": paths}, D.planned_files(p))


def test_files_are_matched_in_code():
    assert matched(["./src//Auth/a.py"], ["src/auth/**"]) and matched(["src/auth/"], ["src/auth/login.py"])
    assert not matched(["src/authors.py"], ["src/auth/**"]) and matched(["anything"], [])
    assert matched([], ["src/auth/**"])  # a plan that lists no files may touch it
    assert matched(["*"], ["src/auth/**"]) and matched(["."], ["src/auth/**"])


def test_an_overdue_decision_is_shown_as_overdue_and_still_holds(world):
    line = world()
    did = decide(line, review_by="2027-01-15")
    now = line.clock() + 400 * 86400
    assert not D.get(line.con, "tasks", did, line.clock())["overdue"] and D.get(line.con, "tasks", did, now)["overdue"]
    [q] = D.questions(line.con, "tasks", "pilot-tasktracker", Plan.model_validate(plan()), now)
    assert "its review was due on 2027-01-15" in q


def test_a_lasting_decision_holds_only_a_plan_that_goes_against_it(world):
    line = world()
    did = decide(line, temporary=False, target="", review_by="")
    ask = lambda a: D.questions(  # noqa: E731
        line.con, "tasks", "pilot-tasktracker",
        Plan.model_validate(plan(decisions=[{"decision": did, "answer": a}])), line.clock(),
    )  # fmt: skip
    assert ask("follow") == [] and "goes against it" in ask("move")[0]


def test_the_life_of_a_decision(world):
    line = world()
    con, now = line.con, line.clock()
    old = decide(line)
    new = decide(line, activate=False, title="Tasks go through the store", supersedes=old)
    assert D.get(con, "tasks", old, now)["status"] == "active"  # a proposal changes nothing
    D.activate(con, "tasks", new, "dana", now)
    assert D.get(con, "tasks", old, now)["status"] == "superseded"
    for act in (D.activate, D.retire):
        with pytest.raises(D.DecisionError):
            act(con, "tasks", old, "dana", now)
        with pytest.raises(D.DecisionError) as e:
            act(con, "hush", new, "dana", now)
        assert e.value.status == 404
    for bad in ({"target": ""}, {"review_by": ""}, {"review_by": "soon"}, {"paths": ["../x"]}, {"repo": "zebra-app"},
                {"temporary": False}, {"title": ""}, {"supersedes": old}):  # fmt: skip
        with pytest.raises(D.DecisionError):
            decide(line, activate=False, **bad)


def test_a_change_that_strays_into_a_temporary_design_is_held(world):
    step = {"id": "S1", "title": "do it", "owner": "dev", "files": ["service/main.py"], "criteria": [1]}
    line = world({("lead", "plan"): [plan(subtasks=[step])], ("dev", "implement"): [dev(SUB)]})
    decide(line, paths=["calc/**"])
    key = drive(line)  # the plan named service/main.py, the Dev changed calc/
    assert line.state(key) == "escalated"
    assert any("the approved plan did not ask about it" in c for c in line.bot_comments(key))
    line.orch.resume(key, here=True)
    line.tick()
    assert line.state(key) == "awaiting-review"


# ------------------------------------------------------------------------------------------------ impact


def pr_of(line) -> str:
    [pr] = line.githost.prs.values()
    return pr["body"]


def test_a_route_another_repo_calls_cannot_be_removed(world):
    keep = {**dev(SUB), "edits": [{"path": "service/main.py", "action": "append", "content": ONE}]}
    line = world({("dev", "implement"): [edit(ONE), keep]})
    key = drive(line)
    line.tick()
    first, second = [c for c in line.harness.calls if c.role == "dev"][:2]
    [e] = second.inputs["failing_evidence"]
    assert "GET /api/tasks/{task_id} is gone" in e["output_tail"] and "web-app (src/api.ts:1)" in e["output_tail"]
    assert line.state(key) == "awaiting-review"
    assert (
        "| known callers | pass: no break found for the 2 known calls to its routes; calls in other repos with an"
        " address only known when it runs: 1; contract not checked for 1 caller without a contract command |"
    ) in pr_of(line)
    assert "web-app" not in pr_of(line)  # the repo is in two projects, and its pull request is read by both


@pytest.mark.parametrize(
    "find,content,found",
    [
        ("def one(task_id: int)", "def one(task_id: int, verbose: bool = False)", ""),
        ("    title: str\n", "    title: str\n    note: str = ''\n", ""),
        ("@app.get('/api/stats')\ndef stats(): ...\n", "", ""),  # nobody calls it
        ("def one(task_id: int)", "def one(task_id: int, team: str)", "now also needs query parameter team"),
        ("    title: str\n", "", "no longer answers with title"),
    ],
)
def test_only_a_change_that_breaks_a_caller_is_a_finding(world, find, content, found):
    line = world({("dev", "implement"): [edit(find, content), {"edits": [], "summary": "nothing"}]})
    drive(line)
    calls = [c for c in line.harness.calls if c.role == "dev"]
    if not found:
        assert len(calls) == 1 and "| known callers | pass" in pr_of(line)
    else:
        assert found in calls[1].inputs["failing_evidence"][0]["output_tail"]


def test_a_caller_outside_the_project_is_a_question_for_a_person_and_never_named(world):
    line = world({("dev", "implement"): [edit("@app.get('/api/hidden')\ndef hidden(): ...\n")]})
    key = drive(line)
    assert line.state(key) == "escalated"
    assert any(f"GET /api/hidden is gone, and a caller {SM.OUTSIDE} uses it" in c for c in line.bot_comments(key))
    line.orch.resume(key, here=True)
    line.tick()
    assert line.state(key) == "awaiting-review"
    seen = everything(line)
    assert "zebra" not in seen and "spy" not in seen and "hush" not in seen.lower()


def test_a_break_on_purpose_goes_to_a_person_and_then_through(world):
    gone = [{"route": "GET /api/tasks/{id}", "why": "Replaced by /api/items"}]
    line = world({("lead", "plan"): [plan(breaks=gone)], ("dev", "implement"): [edit(ONE)]})
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L2", "test", line.clock(), line.f.spec.trust)
    key = to_plan(line)
    assert line.state(key) == "awaiting-plan-approval"
    note = line.bot_comments(key)[-1]
    assert "This plan breaks GET /api/tasks/{id} on purpose. Replaced by /api/items. It is called by web-app." in note
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "awaiting-review" and "1 broken on purpose, as the approved plan says" in pr_of(line)


def test_a_declared_break_covers_only_its_own_route_and_known_callers(world):
    gone = [{"route": "GET /api/stats", "why": "Unused"}]
    line = world({("lead", "plan"): [plan(breaks=gone)], ("dev", "implement"): [edit(ONE), {"edits": []}]})
    drive(line)
    assert len([c for c in line.harness.calls if c.role == "dev"]) > 1  # another route than the one approved


def test_a_caller_that_appeared_after_the_approval_is_asked_about(world):
    gone = [{"route": "GET /api/stats", "why": "Unused"}]
    stats = edit("@app.get('/api/stats')\ndef stats(): ...\n")
    line = world({("lead", "plan"): [plan(breaks=gone)], ("dev", "implement"): [stats]}, hold=("implement",))
    key = drive(line)
    assert any("No caller is known" in c for c in line.bot_comments(key))
    change(line.origin.parent / "web-app.git", {"src/more.ts": "fetch('/api/stats');\n"})
    line.clock.advance(1)
    SM.tick(line.orch)
    db.set_control(line.con, "hold", "")
    line.tick()
    assert line.state(key) == "escalated"
    assert any("web-app was not known to call it" in c for c in line.bot_comments(key))


def test_a_framework_nobody_reads_is_not_checked_rather_than_fine(world):
    line = world({("dev", "implement"): [dev(SUB)]}, web={"main.go": "package main\n", "go.mod": "module web\n"})
    drive(line)
    assert "| known callers | not checked: " in pr_of(line) and "callers written in Go are not read" in pr_of(line)


def test_a_repo_with_no_routes_and_no_callers_gets_no_new_line(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    drive(line)
    assert "known callers" not in pr_of(line)


# ------------------------------------------------------------------------------------------------ contract commands

DROP_ADD = {
    **dev(SUB),
    "edits": [
        {"path": "calc/__init__.py", "action": "write", "content": "def sub(a, b):\n    return a - b\n"},
        {"path": "tests/test_calc.py", "action": "write", "content": "import unittest\n"},
        *dev(SUB)["edits"][1:],
    ],
}


def web_with_contract(**more):
    return {".factory/profile.yaml": CONTRACT, "check.py": CHECK, **more}


def test_a_contract_that_passed_before_and_fails_now_is_a_finding(world):
    line = world({("dev", "implement"): [DROP_ADD, {"edits": []}]}, web=web_with_contract())
    drive(line)
    second = [c for c in line.harness.calls if c.role == "dev"][1]
    [e] = [x for x in second.inputs["failing_evidence"] if x["check"] == "contract of web-app"]
    assert "add is gone from the service" in e["output_tail"] and e["cmd"] == "python3 check.py"
    assert not list(line.workspace.root.glob("work/*contract*"))


def test_a_contract_that_already_failed_is_not_blamed_on_the_ticket(world):
    line = world({("dev", "implement"): [DROP_ADD]}, web=web_with_contract(broken="yes"))
    key = drive(line)
    assert line.state(key) == "awaiting-review" and "1 contract check already failed before" in pr_of(line)


def test_a_contract_that_still_passes_is_reported(world):
    line = world({("dev", "implement"): [dev(SUB)]}, web=web_with_contract())
    drive(line)
    assert "| known callers | pass" in pr_of(line) and "1 contract check passed" in pr_of(line)


def test_a_contract_that_fails_on_a_break_the_plan_declared_is_a_question(world):
    gone = [{"route": "GET /api/tasks/{id}", "why": "Replaced"}]
    drop = {**DROP_ADD, "edits": [*DROP_ADD["edits"], edit(ONE)["edits"][-1]]}
    line = world({("lead", "plan"): [plan(breaks=gone)], ("dev", "implement"): [drop]}, web=web_with_contract())
    key = drive(line)
    assert line.state(key) == "escalated"
    assert any("contract check of web-app fails with this change" in c for c in line.bot_comments(key))


def test_a_contract_that_cannot_run_is_not_a_pass(world):
    broken = {**web_with_contract(), ".factory/profile.yaml": CONTRACT.replace("install: {}", "install: {x: 'false'}")}
    line = world({("dev", "implement"): [dev(SUB)]}, web=broken)
    drive(line)
    assert "| known callers | not checked: " in pr_of(line) and "1 contract check could not run" in pr_of(line)


def test_a_library_without_routes_is_checked_by_the_contract_of_a_repo_that_depends_on_it(world):
    web = web_with_contract(**{".factory/system.yaml": "depends_on: [pilot-tasktracker]\n", "src/api.ts": "\n"})
    line = world({("dev", "implement"): [DROP_ADD, {"edits": []}]}, web=web, known=False)
    change(line.origin, {"service/main.py": None})
    SM.tick(line.orch)
    drive(line)
    second = [c for c in line.harness.calls if c.role == "dev"][1]
    assert any(e["check"] == "contract of web-app" for e in second.inputs["failing_evidence"])


def test_a_caller_that_can_no_longer_be_read_is_not_a_pass(world):
    line = world({("dev", "implement"): [dev(SUB)]})
    line.con.execute("UPDATE map_repos SET error = 'gone', checked_at = ? WHERE repo = 'web-app'", (line.clock(),))
    drive(line)
    assert "| known callers | not checked: " in pr_of(line) and "could not be read again lately" in pr_of(line)


def test_a_sandbox_that_replaces_the_worktrees_git_folder_runs_nothing_on_the_host(world, tmp_path):
    from swfactory.knowledge import source

    line = world({("dev", "implement"): [dev(SUB)]}, hold=("implement",))
    line.workspace.checkout("EVIL-1", str(line.origin), "main")
    path, marker = line.workspace.worktree("EVIL-1"), tmp_path / "ran"
    (path / ".git").unlink()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "filter.x.clean", f"touch {marker}; cat"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "filter.x.smudge", f"touch {marker}; cat"], check=True)
    (path / ".gitattributes").write_text("* filter=x\n")
    (path / "calc/__init__.py").write_text("def add(a, b): ...\n")
    source.git(path, "add", "-A")
    tree = source.git(path, "write-tree").decode().strip()
    source.export(path, tree, tmp_path / "out" / "branch")
    assert (tmp_path / "out/branch/calc/__init__.py").exists() and not marker.exists()


def test_what_belonged_to_a_removed_repo_or_project_is_gone(world):
    line = world()
    decide(line)
    del line.f.spec.repos["web-app"]
    SM.tick(line.orch)
    assert not line.con.execute("SELECT 1 FROM map_facts WHERE repo = 'web-app'").fetchall()
    assert "web-app" not in [c["repo"] for c in SM.Scope(line.con, "tasks").view()["components"]]
    projects.delete_project(line.con, "tasks")
    assert not line.con.execute("SELECT 1 FROM decisions").fetchall()


def test_an_agent_that_proposes_without_end_does_not_stop_people(world):
    line = world(known=False)
    say = {"title": "One more", "context": "Something the code does.", "now": line.clock()}
    for _ in range(D.MAX_OPEN_PROPOSALS):
        D.propose(line.con, "tasks", by=D.MCP, **say)
    with pytest.raises(D.DecisionError):
        D.propose(line.con, "tasks", by=D.MCP, **say)
    assert D.propose(line.con, "tasks", by="dana", **say)["status"] == "proposed"


def test_the_contract_of_a_repo_outside_the_project_is_not_run(world):
    line = world({("dev", "implement"): [DROP_ADD]}, zebra=web_with_contract())
    drive(line)
    assert not line.events("contract_check") and "zebra" not in everything(line)


# ------------------------------------------------------------------------------------------------ failing safe


def test_a_broken_check_on_the_plan_holds_and_a_broken_impact_check_says_not_checked(world, monkeypatch):
    from swfactory.knowledge import impact

    line = world({("dev", "implement"): [dev(SUB)]})
    monkeypatch.setattr(impact, "compare", lambda *a: 1 / 0)
    drive(line)
    assert "| known callers | not checked: it could not run |" in pr_of(line)
    monkeypatch.setattr(D, "matching", lambda *a: 1 / 0)
    t = SimpleNamespace(key="FACT-1", project="tasks", repo="pilot-tasktracker", flags={})
    assert "could not run" in extras.plan_holds(line.orch, t, Plan.model_validate(plan()))[0]
