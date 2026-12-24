"""The factory's side of the records: what it writes is valid, complete and private where it must be."""

import json

import pytest
from releasing import GOOD_DIV, div_change, lines, release_line, release_root, to_review  # noqa: F401
from swf_records import dump, load, read
from test_build import SUB, dev, drive_to_implement
from test_phase9 import merge

from swfactory import records


def kept(line, key):
    return line.f.path(line.f.spec.paths.runs) / key / "records"


def test_the_line_leaves_a_plan_and_a_change_that_anyone_can_read(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive_to_implement(line)
    assert not line.events("records_error"), line.events("records_error")
    p, c = read(kept(line, key) / "plan.json", "plan"), read(kept(line, key) / "change.json", "change")
    assert (p.ticket, p.status, p.approved_by) == (key, "approved", "alice") and p.approved_at
    assert p.criteria and p.subtasks and p.title
    [pr] = line.githost.prs.values()
    assert c.url == pr["url"] and c.branch == "factory/fact-1" and c.commit != c.base_commit
    assert "calc/__init__.py" in c.files and c.ready
    assert {"test:unit", "criterion 1", "security review"} <= {x.name for x in c.checks}


def test_a_plan_nobody_approved_is_a_draft(build_line):
    line = build_line()
    key = line.ticket()
    line.tick()
    assert records.plan(line.con, key) is None
    line.say(key, "1: yes\n2: yes\n3: yes")
    line.tick()
    line.say(key, "/approve")
    line.tick()
    assert line.state(key) == "awaiting-plan-approval"
    p = records.plan(line.con, key)
    assert p.status == "draft" and not p.approved_by and p.approved_at is None


def test_a_change_never_says_what_a_security_check_found():
    found = {"verdict": "fail", "findings": [{"severity": "high", "file": "a.py", "issue": "SECRET-DETAIL", "fix": ""}]}
    [c] = records._checks({"security": found})
    assert c.status == "fail" and "SECRET-DETAIL" not in json.dumps(c.model_dump())


@pytest.mark.parametrize(
    "verify, status",
    [
        ({"perf": {"ok": False, "infra": True, "note": ""}}, "unavailable"),
        ({"security": {"verdict": "pass", "unreviewed_chars": 9}}, "warn"),
        ({"sealed": {"status": "ran", "passed": 1, "total": 2}}, "fail"),
        ({"sealed": {"status": "not-configured"}}, "unavailable"),
        ({"extra_checks": [{"name": "callers", "status": "not checked", "line": "x"}]}, "unavailable"),
    ],
)
def test_what_was_not_checked_is_not_a_pass(verify, status):
    assert [c.status for c in records._checks(verify)] == [status]


def test_a_release_that_was_replaced_says_so_in_its_own_record(release_root, lines):  # noqa: F811
    line = release_line(release_root, lines, lambda call: div_change(GOOD_DIV))
    first = to_review(line, "Add a div helper")
    merge(line, first)
    line.tick()
    [r] = records.releases(line.con, ticket=first)
    file = kept(line, first) / f"release-{r.id}.json"
    assert read(file, "release").status == "released" and read(file).health.requests
    line.con.execute(
        "INSERT INTO releases (ticket, repo, sha, status, started_at) VALUES ('FACT-9', ?, 'b', 'released', 1)",
        (r.repo,),
    )
    line.con.execute("UPDATE releases SET status = 'superseded' WHERE id = ?", (r.id,))
    line.con.execute(
        "INSERT INTO tickets (key, repo, title, creator, state, state_since, created_at, updated_at)"
        " VALUES ('FACT-9', ?, 't', 'a', 'released', 1, 1, 1)",
        (r.repo,),
    )
    records.keep(line.orch, "FACT-9")
    assert read(file).status == "superseded"
    assert not line.events("records_error")


def test_a_disk_that_cannot_be_written_does_not_stop_the_ticket(build_line, monkeypatch):
    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(records, "write", full)
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review" and line.events("records_error")


def test_findings_keep_what_proved_them_apart_and_leave_drills_out(secures, line):
    con = line.scon
    for cid, plants in (("rt-1", ""), ("rt-2", "idor")):
        con.execute(
            "INSERT INTO redteam_campaigns (id, target, plants, started_at, status) VALUES (?, 'app', ?, 1, 'done')",
            (cid, plants),
        )
    q = (
        "INSERT INTO redteam_findings (id, campaign, title, severity, impact, ops_json, chain_dir, verified, found_at,"
        " status) VALUES (?, ?, 'Someone else can read it', 'high', 'x', ?, '/runs/x', 1, 1, ?)"
    )
    ops = json.dumps({"ops": ["GET /a/{id}"]})
    con.executemany(q, [(1, "rt-1", ops, "regressed"), (2, "rt-1", ops, "duplicate"), (3, "rt-2", ops, "open")])
    con.execute(
        "INSERT INTO source_findings (fp, repo, source, first_scan, last_scan, severity, title, file, why, status,"
        " found_at) VALUES ('f', 'app', 'review', 1, 1, 'low', 'Weak hash used', 'a.py', 'w', 'gone', 1)"
    )
    con.execute("UPDATE redteam_findings SET still_works = 1, checked_at = 5.0 WHERE id = 1")
    part = line.orch.security
    attack, source = records.findings(part, ["app"])
    assert (attack.id, attack.status, attack.proven) == ("attack-1", "regressed", True)
    assert attack.proof.still_works is True and attack.proof.checked_at == 5.0
    assert (source.id, source.status, source.proven, source.proof) == ("source-1", "fixed", False, None)
    assert all(load(dump(f)).private for f in (attack, source))
    assert records.findings(part, ["other"]) == [] == records.findings(part, [])


def test_a_decision_survives_the_trip(knows, line):
    from swf_knowledge import decisions, export

    line.tick()
    pid = line.con.execute("SELECT id FROM projects").fetchone()["id"]
    made = decisions.propose(
        line.kcon, pid, title="Poll for now", context="The page asks every five seconds.", by="ann", now=1.0,
        temporary=True, target="Push over a socket", review_when="a second page needs it", paths=["src/**"],
    )  # fmt: skip
    decisions.activate(line.kcon, pid, made["id"], "bob", 2.0)
    [d] = export.decisions(line.kcon, pid, 3.0)
    assert (d.status, d.temporary, d.target, d.paths) == ("active", True, "Push over a socket", ["src/**"])
    assert (d.proposed_by, d.decided_by, d.review_by) == ("ann", "bob", "")


def test_a_repo_may_describe_itself_with_a_component_record(knows):
    """What another tool writes, such as the one that sets the infrastructure up."""
    from swf_knowledge import detect
    from swf_knowledge.detect import Facts

    f = Facts()
    said = "schema: factory.component/1\nname: billing\nkind: service\nhosts: [b.example]\ncommit: abc\nregion: eu\n"
    d = detect._declared(said, f)
    assert (d.kind, d.hosts, f.notes) == ("service", ["b.example"], [])
    for bad in ("schema: factory.component/2\nname: b\n", "schema: factory.plan/1\n", "region: eu\n"):
        f = Facts()
        assert detect._declared(bad, f) == detect.Declared() and "was not used" in f.notes[0], bad


def test_a_release_that_failed_leaves_a_record_too(release_root, lines):  # noqa: F811
    from test_phase9 import push_fix

    line = release_line(release_root, lines, lambda call: div_change(GOOD_DIV))
    key = to_review(line, "Add a div helper")
    push_fix(line, "\nraise SystemExit('boom at import')\n")
    line.con.execute("UPDATE tickets SET state = 'deploy' WHERE key = ?", (key,))
    line.tick()
    [r] = records.releases(line.con, ticket=key)
    assert read(kept(line, key) / f"release-{r.id}.json").status == "failed"


def test_the_command_prints_records_that_read_back(knows, factory_root, capsys):
    from swfactory.cli import main

    root = ["--root", str(factory_root)]
    main([*root, "tracker", "create", "--title", "Filter tasks", "--reporter", "alice", "--assign"])
    main([*root, "tick"])
    main([*root, "decision", "add", "--title", "Poll for now", "--context", "The page asks every five seconds."])
    for kind, n in (("decision", 1), ("plan", 0), ("change", 0), ("finding", 0), ("release", 0), ("component", 1)):
        capsys.readouterr()
        assert main([*root, "records", kind]) == 0
        out = json.loads(capsys.readouterr().out)
        assert len(out) == n and all(load(d, kind) for d in out), kind
    with pytest.raises(SystemExit, match="no project called"):
        main([*root, "records", "plan", "--project", "nope"])
