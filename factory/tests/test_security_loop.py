"""Security Lab phases 4 and 5: a finding's own proof decides when its ticket is fixed, and every fixed flaw is
checked again on each later change. Driven through the real line, with staging replaced by servers in this process."""

import json

import pytest
from test_build import ANSWER_ALL, SUB, dev, drive_to_implement
from test_phase7 import campaign, serve
from test_security_campaign import target

from swfactory.redteam import campaign as rt

READ, WRITE = "GET /api/tasks/{task_id}", "PATCH /api/tasks/{task_id}"
DEAD = "http://127.0.0.1:9"


@pytest.fixture(autouse=True)
def no_rate_limit(factory_root):
    """The targets are servers in this process; the limiter itself is tested in test_phase7."""
    p = factory_root / "security/scope.yaml"
    p.write_text(p.read_text().replace("max_rps: 20", "max_rps: 10000"))


@pytest.fixture(scope="module")
def urls():
    return {
        "open": serve(target(read_task=True, write_task=True)),
        "read_only": serve(target(read_task=True)),
        "clean": serve(target()),
        "hidden": serve(target(hide_field=True)),
    }


def stage(line, *branch, main):
    """The branch's staging on each verify in turn (the last one repeats), and main's."""
    seq, used = list(branch), []

    def make(tree, scope, name):
        if tree is None:
            s = rt.LocalStaging(main)
        else:
            s = rt.LocalStaging(seq.pop(0) if len(seq) > 1 else seq[0], control=main)
        s.scope = scope
        used.append((tree, s))
        return s

    line.orch.security_staging = make
    return used


def finding(line, url) -> tuple[str, int]:
    [f] = campaign(line, rt.LocalStaging(url), plants=())["findings"]
    return f["ticket"], f["id"]


def drive(line, key):
    line.tick()
    for said in (ANSWER_ALL, "/approve", "/approve-plan"):
        line.say(key, said, author="redteam")  # who filed it; nobody else is an approver here
        line.tick()
    for _ in range(4):
        line.tick()


def checks(line, key):
    return [dict(r) for r in line.con.execute("SELECT * FROM security_checks WHERE ticket = ? ORDER BY id", (key,))]


def status(line, fid):
    return line.con.execute("SELECT status FROM redteam_findings WHERE id = ?", (fid,)).fetchone()[0]


def fixed_flaw(line, urls) -> int:
    """A flaw found and fixed earlier: a standing check from now on."""
    [f] = campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)["findings"]
    assert rt.verify_fixed(line.f, line.con, rt.LocalStaging(urls["clean"]), f["id"])["status"] == "fixed"
    return f["id"]


def verify_record(line, key, n=1):
    return json.loads((line.f.path("runs.nosync") / key / f"verify-{n}.json").read_text())


def test_a_fix_that_does_not_fix_goes_back_and_the_real_fix_closes_the_finding(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB), {"edits": [], "summary": "again"}]})
    key, fid = finding(line, urls["open"])
    stage(line, urls["read_only"], urls["clean"], main=urls["open"])  # the first try closes only the write
    drive(line, key)
    first, second = checks(line, key)[:2], checks(line, key)[2:]
    assert {c["op"]: c["verdict"] for c in first} == {READ: "block", WRITE: "pass"}
    assert {c["verdict"] for c in second} == {"pass"}
    assert ("verify", "implement") in line.transitions(key) and line.state(key) == "awaiting-review"
    assert status(line, fid) == "open"  # a pull request is not a fix: main still has the flaw

    stage(line, urls["clean"], main=urls["clean"])
    [pr] = line.githost.prs.values()
    assert "2 of 2 known flaws stay closed" in pr["body"]
    pr["state"] = "MERGED"
    line.tick()
    assert line.state(key) == "monitor" and status(line, fid) == "fixed"


def test_the_dev_is_told_what_failed_but_never_sees_the_proof(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB), {"edits": [], "summary": "again"}]})
    key, _ = finding(line, urls["open"])
    stage(line, urls["open"], urls["clean"], main=urls["open"])
    drive(line, key)
    calls = [json.dumps(c.inputs) for c in line.harness.calls if (c.role, c.stage) == ("dev", "implement")]
    assert len(calls) == 2 and "still works on the branch" not in calls[0]
    assert f"{READ}: The flaw this ticket reports still works on the branch" in calls[1]  # what failed, by name
    assert not any(w in calls[1] for w in ("body_contains", "{secret}", "{marker}", '\\"attacker\\"'))  # not how
    # the pull request may be public: it says how many, never where
    row = next(ln for ln in line.githost.prs[max(line.githost.prs)]["body"].splitlines() if "security attacks" in ln)
    assert "/api/" not in row


@pytest.mark.parametrize(
    ("severity", "main", "verdict"),
    [("critical", "clean", "block"), ("low", "clean", "advice"), ("critical", "open", "advice")],
    ids=["brought-back", "below-the-blocking-severity", "already-on-main"],
)
def test_a_known_flaw_stops_only_the_change_that_brings_it_back(build_line, urls, severity, main, verdict):
    line = build_line({("dev", "implement"): [dev(SUB), {"edits": [], "summary": "again"}]})
    fid = fixed_flaw(line, urls)
    line.con.execute("UPDATE redteam_findings SET severity = ? WHERE id = ?", (severity, fid))
    stage(line, urls["open"], urls["clean"], main=urls[main])
    key = drive_to_implement(line)
    line.tick()
    got = checks(line, key)
    assert {c["verdict"] for c in got[:2]} == {verdict} and all(c["kind"] == "standing" for c in got)
    assert (("verify", "implement") in line.transitions(key)) == (verdict == "block")
    assert line.state(key) == "awaiting-review"


def test_checks_that_cannot_run_are_never_a_pass(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key, fid = finding(line, urls["open"])
    stage(line, DEAD, main=DEAD)  # nothing runs anywhere: the environment is at fault
    drive(line, key)
    assert line.state(key) == "escalated" and status(line, fid) == "open"
    assert {c["verdict"] for c in checks(line, key)} == {"infra"}


def test_staging_that_will_not_build_escalates(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key, _ = finding(line, urls["open"])

    def broken(tree, scope, name):
        raise RuntimeError("docker build failed")

    line.orch.security_staging = broken
    drive(line, key)
    assert line.state(key) == "escalated"
    assert verify_record(line, key)["security_checks"]["error"] == "staging could not start"


def test_a_fix_that_breaks_the_route_for_its_owner_goes_back(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB), {"edits": [], "summary": "again"}]})
    key, _ = finding(line, urls["open"])
    stage(line, urls["hidden"], urls["clean"], main=urls["open"])
    drive(line, key)
    assert {(c["outcome"], c["main_outcome"], c["verdict"]) for c in checks(line, key)[:2]} == {
        ("inconclusive", "reproduced", "block")
    }


def test_a_merge_that_leaves_the_flaw_on_main_holds_the_ticket_open(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key, fid = finding(line, urls["open"])
    stage(line, urls["clean"], main=urls["open"])
    drive(line, key)
    [pr] = line.githost.prs.values()
    pr["state"] = "MERGED"
    line.tick()
    assert any("still works on main" in c for c in line.bot_comments(key))
    line.clock.t += 15 * 86400
    line.tick()
    assert line.state(key) == "monitor" and status(line, fid) == "open"  # the window passed; the flaw did not
    stage(line, urls["clean"], main=urls["clean"])
    line.clock.t += 86400
    line.tick()
    assert line.state(key) == "done" and status(line, fid) == "fixed"


def test_a_repo_with_no_known_flaws_builds_no_staging(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    used = stage(line, urls["open"], main=urls["open"])
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review" and used == [] and checks(line, key) == []


def test_the_change_is_what_gets_attacked(build_line, urls):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    fixed_flaw(line, urls)
    used = stage(line, urls["clean"], main=urls["clean"])
    seen = []
    make = line.orch.security_staging
    line.orch.security_staging = lambda tree, scope, name: (
        seen.append("def sub" in (tree / "calc/__init__.py").read_text()),
        make(tree, scope, name),
    )[1]
    drive_to_implement(line)
    assert seen == [True] and used
