"""Security Lab phase 3: whole-source review and scanners. What matters is what code decides: every line has a
reader, a quote is real, severities have a floor, and anything that did not run is a gap, never a clean result."""

import json
import subprocess

import pytest
from swf_security import source_review as sr

from swfactory import cli, security_part

APP = """from db import run


@router.get("/items/{item_id}")
def item(item_id: str):
    return run(f"SELECT * FROM items WHERE id = '{item_id}'")
"""
QUOTE = "return run(f\"SELECT * FROM items WHERE id = '{item_id}'\")"


def flaw(**over) -> dict:
    return {"severity": "low", "cwe": "CWE-89", "title": "Item id is joined into a query", "quote": QUOTE,
            "why": "The path reaches the query text.", "fix": "Use parameters.", **over}  # fmt: skip


@pytest.fixture
def tree(tmp_path):
    t = tmp_path / "repo"
    files = {"app.py": APP, "db.py": "def run(q):\n    return CONN.execute(q)\n", "README.md": "# hi\n",
             "node_modules/x/i.js": "x\n", "empty.py": "",
             "big.py": "".join(f"x{i} = {i}\n" for i in range(4000))}  # fmt: skip
    for name, body in files.items():
        (t / name).parent.mkdir(parents=True, exist_ok=True)
        (t / name).write_text(body)
    (t / "link.py").symlink_to("/etc/hosts")
    commit(t, init=True)
    return t


def commit(t, init=False):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    if init:
        subprocess.run([*git, "init", "-q"], cwd=t, check=True)
    subprocess.run([*git, "add", "-Af"], cwd=t, check=True)
    subprocess.run([*git, "commit", "-qm", "x"], cwd=t, check=True)


def reviewer(*found, file="app.py"):
    return lambda call: {"findings": list(found) if call.inputs["part"].startswith(file + " ") else []}


def scan(line, tree, *found, judge="confirmed", **kw):
    line.harness.script = {
        ("source-review", "source-review"): reviewer(*found),
        ("source-judge", "source-judge"): lambda c: {"verdict": judge, "reason": "Seen in the code."},
        **kw.pop("script", {}),
    }
    kw.setdefault("scanners", ())
    return sr.scan(line.lab, "pilot-tasktracker", tree, **kw)


def test_every_file_is_read_in_full_or_listed_with_a_reason(tree):
    parts, skipped = sr.segments(tree)
    assert {s["file"]: s["why"] for s in skipped} == {
        "README.md": "not source code", "node_modules/x/i.js": "generated or third-party",
        "empty.py": "empty", "link.py": "a link"}  # fmt: skip
    big = [(p["start"], p["end"]) for p in parts if p["file"] == "big.py"]
    assert len(big) > 1 and big[0][0] == 1 and big[-1][1] == 4000
    assert all(b[0] == a[1] + 1 for a, b in zip(big, big[1:], strict=False))  # no line missed or read twice


def test_a_confirmed_flaw_is_kept_with_its_real_line_and_a_floor_on_its_severity(line, tree):
    res = scan(line, tree, flaw())
    [f] = sr.findings(line.scon)
    assert (f["file"], f["line"], f["severity"], f["status"]) == ("app.py", 6, "high", "open")  # the model said low
    assert res["status"] == "done" and res["parts_read"] == res["parts"] and res["cost_usd"] > 0
    judged = next(c.inputs for c in line.harness.calls if c.role == "source-judge")
    assert "db.py" in judged["files"] and judged["defence"]  # what the file imports, and the case against


@pytest.mark.parametrize(("verdict", "status"), [("rejected", []), ("unsure", ["unsure"])])
def test_the_judge_can_reject_but_unsure_stays_for_a_person(line, tree, verdict, status):
    scan(line, tree, flaw(), judge=verdict)
    assert [f["status"] for f in sr.findings(line.scon)] == status


def test_a_quote_that_is_not_in_the_file_drops_the_finding(line, tree):
    scan(line, tree, flaw(quote="cursor.execute(query + user_input)"))
    assert sr.findings(line.scon, status=("open", "unsure", "rejected")) == []
    assert line.events("source_quote_missing")


def test_the_same_flaw_is_one_finding_across_reports_and_scans(line, tree):
    scan(line, tree, flaw(), flaw(title="SQL text is built from the path", quote="def item(item_id: str):"))
    [f] = sr.findings(line.scon)
    (tree / "app.py").write_text("# a new first line\n" + APP)
    commit(tree)
    before = len([c for c in line.harness.calls if c.role == "source-judge"])
    scan(line, tree, flaw())
    [again] = sr.findings(line.scon)
    assert again["id"] == f["id"] and again["line"] == 7
    assert len([c for c in line.harness.calls if c.role == "source-judge"]) == before  # not judged, or paid for, twice


def test_a_fixed_flaw_is_gone_and_a_dismissed_one_stays_dismissed(line, tree):
    scan(line, tree, flaw())
    scan(line, tree)
    assert sr.findings(line.scon) == [] and [f["status"] for f in sr.findings(line.scon, status=("gone",))] == ["gone"]
    scan(line, tree, flaw())
    [f] = sr.findings(line.scon)  # it came back
    with pytest.raises(ValueError, match="say why"):
        sr.dismiss(line.lab, f["id"], " ", "me")
    sr.dismiss(line.lab, f["id"], "ids are checked by the gateway", "me")
    scan(line, tree, flaw())
    assert sr.findings(line.scon) == []


def test_the_spend_cap_pauses_and_the_next_scan_goes_on(line, tree):
    first = scan(line, tree, flaw(), max_usd=0.0000001)
    assert first["status"] == "paused" and first["parts_read"] == 1 and "cap" in first["gaps"][0]
    second = scan(line, tree, flaw())
    assert second["resumed"] and second["scan"] == first["scan"] and second["status"] == "done"
    parts = [c.inputs["part"] for c in line.harness.calls if c.role == "source-review"]
    assert len(parts) == len(set(parts)) == second["parts"]  # each part was paid for once


def test_a_reply_that_cannot_be_used_is_a_gap_and_clears_nothing(line, tree):
    scan(line, tree, flaw())
    res = scan(line, tree, script={("source-review", "source-review"): lambda c: {"nonsense": 1}})
    assert res["parts_read"] == 0 and any("not reviewed" in g for g in res["gaps"])
    assert len(sr.findings(line.scon)) == 1  # nobody looked, so it is not gone


def test_a_long_defence_is_cut_and_the_finding_is_still_judged(line, tree):
    long = {("source-defend", "source-defend"): lambda c: {"case": "The route is public. " * 200}}
    assert scan(line, tree, flaw(), script=long)["gaps"][0].startswith("gitleaks")  # no part was lost
    [judged] = [c for c in line.harness.calls if c.role == "source-judge"]
    assert len(judged.inputs["defence"]) == 2500
    assert [f["status"] for f in sr.findings(line.scon)] == ["open"]


@pytest.mark.parametrize("role", ["source-advocate", "source-defend", "source-judge"])
def test_a_finding_nobody_could_judge_is_kept_for_a_person(line, tree, role):
    res = scan(line, tree, flaw(), script={(role, role): lambda c: {"nonsense": 1}})
    [f] = sr.findings(line.scon)
    assert f["status"] == "unsure" and "Not judged" in f["note"] and res["parts_read"] == res["parts"]


def test_a_rerun_on_the_same_commit_reads_only_the_parts_that_failed(line, tree):
    def broken(call):
        return {"nonsense": 1} if call.inputs["part"].startswith("db.py ") else {"findings": []}

    first = scan(line, tree, script={("source-review", "source-review"): broken})
    assert first["parts_read"] == first["parts"] - 1
    line.harness.calls.clear()
    second = scan(line, tree)
    assert second["scan"] == first["scan"] and second["parts_read"] == second["parts"]
    assert [c.inputs["part"][:6] for c in line.harness.calls] == ["db.py "]
    assert not any("not reviewed" in g for g in second["gaps"])
    assert not scan(line, tree)["resumed"]  # nothing left over: a new scan


def test_the_judge_hears_both_sides_and_neither_side_hears_the_other(line, tree):
    scan(line, tree, flaw())
    by = {c.role: c.inputs for c in line.harness.calls if c.role != "source-review"}
    assert by["source-judge"]["case_for"] and by["source-judge"]["defence"]
    assert not {"case_for", "defence"} & (set(by["source-advocate"]) | set(by["source-defend"]))


def test_a_reviewer_sees_what_a_part_uses_and_who_calls_it(line, tree):
    (tree / "lib.py").write_text("def lookup(token):\n    return token\n")
    (tree / "app.py").write_text(
        "from db import run\nfrom lib import lookup\n\n\ndef handler(r):\n    return lookup(r)  # ask ann@example.com\n"
    )
    commit(tree)
    scan(line, tree)
    seen = {c.inputs["part"].split(" ")[0]: c.inputs for c in line.harness.calls}
    assert "uses" not in seen["app.py"]  # it raised no question, so it was read alone
    assert "return lookup(r)" in seen["lib.py"]["used_by"]["app.py"]  # "token" is a sign-in question
    assert "ann@example.com" in seen["lib.py"]["used_by"]["app.py"]  # code is never masked: it would mislead
    assert list(seen["lib.py"]["files"]) == ["lib.py"]


def both(line, tree):
    """The review and semgrep report the same line; semgrep also reports another one."""
    scan(line, tree, flaw(), scanners=("semgrep",), run_scanner=lambda *a: REPORTS["semgrep"])
    return {f["line"]: f for f in sr.findings(line.scon)}


def test_one_flaw_found_by_two_tools_is_listed_once(line, tree):
    listed = both(line, tree)
    [one] = [f for f in listed.values() if f["also"]]
    assert one["source"] == "review" and one["also"] == ["semgrep"]
    assert len(line.scon.execute("SELECT 1 FROM source_findings").fetchall()) == len(listed) + 1  # both rows are kept
    # a decision on it is a decision on both
    sr.dismiss(line.lab, one["id"], "It is a test route.", by="me")
    assert not any(f["line"] == one["line"] for f in sr.findings(line.scon))


def test_a_ticket_for_a_flaw_two_tools_found_covers_both(line, tree):
    [one] = [f for f in both(line, tree).values() if f["also"]]
    key = security_part.file_ticket(line.f, line.con, line.tracker, one["twins"][0])  # through either report
    rows = line.scon.execute("SELECT source FROM source_findings WHERE ticket = ?", (key,)).fetchall()
    assert {r[0] for r in rows} == {"review", "semgrep"}
    with pytest.raises(ValueError):
        security_part.file_ticket(line.f, line.con, line.tracker, one["id"])


def test_a_part_the_model_declines_is_a_gap_and_other_files_can_still_close(line, tree):
    scan(line, tree, flaw())
    assert [f["file"] for f in sr.findings(line.scon)] == ["app.py"]
    (tree / "app.py").write_text("def nothing():\n    return 1\n")
    commit(tree)

    def report(call):
        return {"_unparseable": "", "_finish": "SAFETY"} if "db.py" in call.inputs["files"] else {"findings": []}

    res = scan(line, tree, script={("source-review", "source-review"): report})
    assert any("declined" in g for g in res["gaps"]) and sr.findings(line.scon) == []


def test_a_flaw_marked_as_fixed_is_no_false_alarm_and_opens_again_if_reported(line, tree):
    scan(line, tree, flaw())
    [f] = sr.findings(line.scon)
    with pytest.raises(ValueError):
        sr.mark_fixed(line.lab, f["id"], " ", "me")
    sr.mark_fixed(line.lab, f["id"], "Fixed in change 12.", "me")
    assert sr.findings(line.scon) == []
    with pytest.raises(ValueError):
        sr.mark_fixed(line.lab, f["id"], "Fixed in change 12.", "me")
    (tree / "new.py").write_text("x = 1\n")
    commit(tree)
    scan(line, tree, flaw())
    assert [x["status"] for x in sr.findings(line.scon)] == ["open"]


REPORTS = {
    "gitleaks": [{"RuleID": "aws-key", "Description": "AWS key", "File": "/src/app.py",
                  "StartLine": 2, "Secret": "AKIAREAL"}],
    "semgrep": {"errors": [], "paths": {"scanned": ["app.py"]}, "results": [
        {"check_id": "a.b.raw-query", "path": "/src/app.py", "start": {"line": n}, "extra": {
            "severity": "ERROR", "message": "m", "lines": "requires login", "metadata": {"cwe": ["CWE-89: SQL"]}}}
        for n in (4, 6)]},
    "trivy": {"Results": [{"Target": "req.txt", "Vulnerabilities": [
        {"VulnerabilityID": "CVE-1", "PkgName": "lib", "InstalledVersion": "1", "FixedVersion": "2",
         "Severity": "CRITICAL", "CweIDs": ["CWE-20"], "Title": "bad"}]}]},
}  # fmt: skip


def test_scanner_reports_become_findings_and_never_keep_a_secret(line, tree):
    scan(line, tree, scanners=tuple(REPORTS), run_scanner=lambda n, t, o: REPORTS[n])
    rows = sr.findings(line.scon)
    assert [(r["source"], r["severity"]) for r in rows] == [
        ("trivy", "critical"), ("gitleaks", "high"), ("semgrep", "high"), ("semgrep", "high")]  # fmt: skip
    assert "AKIAREAL" not in json.dumps(rows) and rows[1]["file"] == "app.py"
    assert "SELECT" not in json.dumps(rows)  # nor the line semgrep points at, which may hold one


def test_a_scanner_that_fails_is_a_gap_and_clears_nothing(line, tree):
    scan(line, tree, scanners=("trivy",), run_scanner=lambda n, t, o: REPORTS[n])

    def broken(name, tree, out):
        raise RuntimeError("no image")

    res = scan(line, tree, scanners=("trivy",), run_scanner=broken)
    assert any("trivy did not run" in g for g in res["gaps"]) and any("semgrep was not run" in g for g in res["gaps"])
    assert len(sr.findings(line.scon)) == 1


def test_a_scanner_that_read_nothing_is_a_gap(line, tree):
    """Seen live: semgrep in a linked worktree scanned no files and exited cleanly."""
    empty = {"errors": [], "results": [], "paths": {"scanned": []}}
    res = scan(line, tree, scanners=("semgrep",), run_scanner=lambda n, t, o: empty)
    assert "semgrep: it read no files" in res["gaps"]


def test_scanners_get_the_tracked_files_without_git(line, tree):
    seen = []
    scan(line, tree, scanners=("trivy",), run_scanner=lambda n, t, o: seen.extend(p.name for p in t.iterdir()) or {})
    assert "app.py" in seen and ".git" not in seen


def test_a_finding_becomes_a_ticket_once_and_never_on_a_public_repo(line, tree):
    scan(line, tree, flaw())
    [f] = sr.findings(line.scon)
    line.tracker.public = lambda project: True
    with pytest.raises(ValueError, match="public"):
        security_part.file_ticket(line.f, line.con, line.tracker, f["id"])
    line.tracker.public = lambda project: False
    key = security_part.file_ticket(line.f, line.con, line.tracker, f["id"])
    issue = line.tracker.get_issue(key)
    assert issue.issue_type == "Bug" and "app.py:6" in issue.description
    with pytest.raises(ValueError, match="filed"):
        security_part.file_ticket(line.f, line.con, line.tracker, f["id"])


def test_exports(line, tree):
    scan(line, tree, flaw())
    rows = sr.findings(line.scon)
    run = json.loads(sr.export(rows, "sarif"))["runs"][0]
    [r] = run["results"]
    assert r["level"] == "error" and r["ruleId"] == run["tool"]["driver"]["rules"][0]["id"]
    assert r["locations"][0]["physicalLocation"]["region"]["startLine"] == 6
    assert json.loads(sr.export(rows, "json"))[0]["cwe"] == "CWE-89" and "app.py:6" in sr.export(rows, "md")


def test_a_ci_job_fails_on_a_finding_and_on_a_check_that_did_not_run(factory_root, monkeypatch, capsys):
    def run(*extra):
        return cli.main(["--root", str(factory_root), "security", "scan", "--no-review", *extra])

    def answers(reports):
        monkeypatch.setattr(
            sr.scan, "__kwdefaults__", {**sr.scan.__kwdefaults__, "run_scanner": lambda n, t, o: reports[n]}
        )

    answers(REPORTS)
    assert run() == 0  # without --fail-on it only reports
    assert run("--fail-on", "high") == 3  # the review did not run: that is not a pass
    monkeypatch.setattr(sr, "summary", lambda con, repo: {"gaps": [], "status": "done"})
    assert run("--fail-on", "high") == 1
    answers({"gitleaks": [], "semgrep": {"paths": {"scanned": ["a"]}}, "trivy": {}})
    assert run("--fail-on", "high") == 0
