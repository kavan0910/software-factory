"""The attack on routes a change can reach: it catches a flaw nobody has reported, blames only the change that made
it, and says what it did not try. Also: the scan a risky merge asks for."""

import json
import types

import pytest
from swf_security import surface
from swf_security import view as security_view
from test_build import SUB, dev, drive_to_implement
from test_security_loop import DEAD, READ, WRITE, checks, no_rate_limit, stage, urls  # noqa: F401 - fixtures

from swfactory import db, report

ROUTES = {
    "action": "write",
    "path": "calc/routes.py",
    "content": 'from calc.service import get\n\n\n@app.get("/api/tasks/{task_id}")\ndef read(task_id):\n'
    '    return get(task_id)\n\n\n@app.patch("/api/tasks/{task_id}")\ndef write(task_id):\n    return get(task_id)\n',
}
AGAIN = {"edits": [], "summary": "again"}


def touching(build_line):
    first = dev(SUB)
    first["edits"] = [*first["edits"], ROUTES]
    return build_line({("dev", "implement"): [first, AGAIN]})


def test_a_new_flaw_stops_the_change_that_makes_it(build_line, urls):  # noqa: F811
    line = touching(build_line)
    stage(line, urls["open"], urls["clean"], main=urls["clean"])
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    got = checks(line, key)
    # Each reached route gets one check per attack shape. The leak (access by id) blocks the change on both routes;
    # the signed-out shape passes there (the routes still demand a token), and on the clean re-build every shape does.
    assert {(c["op"], c["kind"]) for c in got if c["verdict"] == "block"} == {
        (READ, "changed"),
        (WRITE, "changed"),
    }
    assert {c["verdict"] for c in got} == {"block", "pass"}
    assert ("verify", "implement") in line.transitions(key) and line.state(key) == "awaiting-review"
    told = [json.dumps(c.inputs) for c in line.harness.calls if (c.role, c.stage) == ("dev", "implement")][1]
    assert "main does not allow that" in told and "{secret}" not in told and "body_contains" not in told
    body = line.githost.prs[max(line.githost.prs)]["body"]
    assert "2 of 2 routes this change can reach refuse another person's record" in body and "/api/tasks" not in "".join(
        ln for ln in body.splitlines() if "security attacks" in ln
    )


def test_the_gate_blocks_a_new_signed_out_flaw_not_just_access_by_id(build_line, urls):  # noqa: F811
    # The whole point of running every shape on a changed route: a change that makes a record readable with no
    # token at all must be stopped, and the Dev told it is an authentication problem, not an access-control one.
    from test_security_shapes import make_target
    from test_security_shapes import serve as serve_shapes

    signout, clean = serve_shapes(make_target("signout")), serve_shapes(make_target(None))
    line = touching(build_line)
    stage(line, signout, clean, main=clean)  # branch: the task reads with no token; main: it requires one
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    got = checks(line, key)
    # On the branch the access-by-id attack is refused (the attacker is signed in but not a member); only the
    # signed-out shape works, so the block must come from it.
    assert any(c["op"] == READ and c["kind"] == "changed" and c["verdict"] == "block" for c in got)
    told = [json.dumps(c.inputs) for c in line.harness.calls if (c.role, c.stage) == ("dev", "implement")][1]
    assert "no sign-in" in told and "require authentication" in told  # the signed-out remedy, not access-control
    assert "access to the record" not in told


def test_a_flaw_main_already_has_does_not_stop_the_change(build_line, urls):  # noqa: F811
    line = touching(build_line)
    stage(line, urls["open"], main=urls["open"])
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    # The access-by-id leak is advice (main has it too); the signed-out shape passes. Neither blocks the change.
    assert {c["verdict"] for c in checks(line, key)} == {"advice", "pass"} and line.state(key) == "awaiting-review"


def test_a_flaw_on_a_route_main_does_not_have_is_the_changes_own(build_line, urls):  # noqa: F811
    from fastapi import APIRouter, FastAPI
    from test_phase7 import serve

    bare, api = FastAPI(), APIRouter(prefix="/api")
    api.add_api_route("/health", lambda: {}, methods=["GET"])
    bare.include_router(api)
    line = touching(build_line)
    stage(line, urls["open"], urls["clean"], main=serve(bare))
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    blocks = [c for c in checks(line, key) if c["verdict"] == "block"]
    assert blocks and {(c["main_outcome"], c["verdict"]) for c in blocks} == {("inconclusive", "block")}


def test_staging_that_fails_is_reported_but_holds_nothing_without_a_known_flaw(build_line, urls):  # noqa: F811
    line = touching(build_line)
    stage(line, DEAD, main=DEAD)
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    assert line.state(key) == "awaiting-review" and checks(line, key) == []
    said = json.loads((line.f.path("runs.nosync") / key / "verify-1.json").read_text())["security_checks"]
    assert said["changed_not_tried"] == 2
    assert report.security_checks_line(said).startswith("not checked")  # never "pass"


def test_it_can_be_turned_off(build_line, urls):  # noqa: F811
    line = touching(build_line)
    line.f.spec.security.changed_routes = False
    used = stage(line, urls["open"], main=urls["clean"])
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    assert used == [] and line.state(key) == "awaiting-review"


@pytest.fixture
def app(tmp_path):
    files = {
        "app/main.py": "from app.routers import (\n    tasks,\n    users,\n)\napp.include_router(tasks.router)\n",
        "app/routers/tasks.py": "from app.services.tasks import S\n@router.get('/tasks/{id}')\ndef a(): ...\n",
        "app/routers/users.py": "from app.db import con\n@router.get('/users/{id}')\ndef b(): ...\n",
        "app/services/tasks.py": "from app.db import con\n",
        "app/db.py": "con = 1\n",
        "app/unused.py": "x = 1\n",
        "tests/test_a.py": "from app.main import app\n",
    }
    for name, body in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(body)
    return tmp_path, list(files)


@pytest.mark.parametrize(
    ("changed", "reached"),
    [
        (["app/routers/tasks.py"], ["/tasks/{id}"]),
        (["app/services/tasks.py"], ["/tasks/{id}"]),
        (["app/db.py"], ["/users/{id}", "/tasks/{id}"]),  # the closer one first
        (["app/main.py"], ["/tasks/{id}", "/users/{id}"]),  # it mounts them all
        (["app/unused.py"], []),
        (["tests/test_a.py", "README.md"], []),
    ],
    ids=["route", "service", "shared", "mounts", "unused", "tests"],
)
def test_which_routes_a_change_can_reach(app, changed, reached):
    tree, files = app
    assert [r["path"] for r in surface.affected(tree, files, changed)] == reached


@pytest.mark.parametrize(
    ("verify", "asked"),
    [
        ({"changed_files": ["backend/uv.lock"]}, True),
        ({"changed_files": [".github/workflows/ci.yml"]}, True),
        ({"changed_files": ["a.py"], "security_checks": {"changed_routes": 1}}, True),
        ({"changed_files": ["README.md", "docs/Dockerfile-notes/x.md"]}, False),
    ],
)
def test_a_risky_merge_asks_for_one_scan_without_a_model(line, verify, asked):
    for _ in range(2):
        t = types.SimpleNamespace(key="T-1", repo="pilot-tasktracker", flags={"verify": verify})
        line.orch.security_merged(t)
    assert bool(db.get_control(line.scon, "security_scan_queue", "")) is asked
    started = []

    class Proc:
        def poll(self):
            return 0

    def start(repo, review):
        started.append((repo, review))
        return Proc()

    line.f.spec.security.scan_review = True  # the paid review belongs to the schedule, not to a merge
    for _ in range(2):
        line.lab.start_scan = start
        security_view.tick(line.lab)
    assert started == ([("pilot-tasktracker", False)] if asked else [])
    assert db.get_control(line.scon, "security_scan_queue", "") == ""
