"""Phase 3: metrics, scorers, lessons, learned clarification and the improver. The plan's "done when": a run with a
low Verbosity or Redundant Tests score produces an improver PR that changes the factory definition.
"""

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from conftest import HOUR
from test_build import DESC, SUB, TEST_SUB, TITLE, dev, remote_branches

from swfactory import clarify, db, improver, scoring, trust
from swfactory import metrics as M
from swfactory.cli import main
from swfactory.config import load_factory, validate
from swfactory.lessons import HashEmbedder, Lessons, cosine
from swfactory.orchestrator import IllegalTransition
from swfactory.tracker.jira import JiraTracker

DAY = 24 * HOUR
VERBOSE_Q = (
    "Just to confirm, I'd love to understand in order to better understand your needs exactly which of the many"
    " possible people across the whole organisation should be able to see and use this new helper when it ships?"
)


def drive(line, answer="1. members of the project", title=TITLE, desc=DESC) -> str:
    key = line.ticket(title=title, desc=desc)
    line.tick()
    line.say(key, answer)
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    line.tick()
    return key


def verbose_pm():
    return {"questions": [{"text": VERBOSE_Q, "predicted": "members of the project", "confidence": 0.7}]}


def score(line, key, name):
    return line.con.execute("SELECT * FROM scores WHERE ticket = ? AND scorer = ?", (key, name)).fetchone()


def factory_origin(line, tmp_path: Path) -> Path:
    """The factory definition published as a bare git repo laid out like the real one (definition under factory/)."""
    src = tmp_path / "factory-src"
    shutil.copytree(line.f.root, src / "factory", ignore=shutil.ignore_patterns("work", "*.nosync", ".factory-state*"))
    git = lambda *a, cwd=src: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "factory")
    origin = tmp_path / "factory-origin.git"
    git("clone", "-q", "--bare", str(src), str(origin), cwd=tmp_path)
    line.f.spec.self_improvement.repo_url = str(origin)
    return origin


def show(origin: Path, ref: str, path: str) -> str:
    return subprocess.run(
        ["git", "show", f"{ref}:{path}"], cwd=origin, capture_output=True, text=True, check=True
    ).stdout


def no_errors(line):
    assert not line.events("score_error"), line.events("score_error")
    assert not line.events("retro_error"), line.events("retro_error")


# ---------------------------------------------------------------- the done-when


def test_phase3_done_when_low_verbosity_becomes_an_improver_pr(build_line, tmp_path):
    line = build_line({("pm", "clarify"): [verbose_pm()], ("dev", "implement"): [dev(SUB)]})
    key = drive(line)
    assert line.state(key) == "awaiting-review"
    no_errors(line)
    v = score(line, key, "verbosity")
    assert v and not v["passed"] and v["score"] < v["threshold"]
    assert "leads toward an answer" in v["evidence_json"] and "filler" in v["evidence_json"]
    assert score(line, key, "stage_compliance")["passed"]

    origin = factory_origin(line, tmp_path)
    [res] = improver.improve(line.orch.ctx, line.workspace, line.githost)
    assert res["status"] == "open" and res["scorer"] == "verbosity" and res["tickets"] == [key]
    branch = res["branch"]
    assert branch in remote_branches(origin)
    before = show(origin, "main", "factory/skills/brevity/SKILL.md")
    after = show(origin, branch, "factory/skills/brevity/SKILL.md")
    assert after.startswith(before) and "Learned rule" in after and key in after
    [pr] = [p for p in line.githost.prs.values() if p["branch"] == branch]
    assert pr["title"].startswith("[improver]") and key in pr["body"] and "factory validate" in pr["body"]
    # the branch still validates
    wt = tmp_path / "check"
    subprocess.run(["git", "clone", "-q", "-b", branch, str(origin), str(wt)], check=True, capture_output=True)
    assert validate(wt / "factory") == []
    # the same failures never open a second PR while it is open or merged
    assert improver.improve(line.orch.ctx, line.workspace, line.githost) == []
    pr["state"] = "MERGED"
    assert improver.improve(line.orch.ctx, line.workspace, line.githost) == []
    assert line.con.execute("SELECT status FROM improvements").fetchone()[0] == "merged"
    # the improver's spend is tracked on its own
    assert line.con.execute("SELECT COUNT(*) FROM runs WHERE agent = 'improver'").fetchone()[0] == 1


def test_redundant_tests_become_an_improver_pr_on_the_tdd_skill(build_line, tmp_path):
    dup = TEST_SUB + "\n    def test_sub_again(self):\n        self.assertEqual(sub(5, 3), 2)\n"
    change = dev(SUB)
    change["edits"][1]["content"] = dup
    line = build_line({("dev", "implement"): [change]})
    key = drive(line, answer="1. Arithmetic helpers\n2. members of the project")
    no_errors(line)
    r = score(line, key, "redundant_tests")
    assert r["score"] == 0.5 and not r["passed"] and "test_sub_again repeats" in r["evidence_json"]
    origin = factory_origin(line, tmp_path)
    [res] = improver.improve(line.orch.ctx, line.workspace, line.githost, only="redundant_tests")
    assert "Learned rule" in show(origin, res["branch"], "factory/skills/tdd/SKILL.md")


def test_improver_refuses_edits_outside_the_definition(build_line, tmp_path):
    line = build_line({("pm", "clarify"): [verbose_pm()], ("dev", "implement"): [dev(SUB)]})
    drive(line)
    factory_origin(line, tmp_path)
    line.harness.script[("improver", "improve")] = [
        {
            "title": "Rewrite the engine",
            "rationale": "x",
            "expected_effect": "x",
            "edits": [{"path": "../src/swfactory/brevity.py", "action": "write", "content": ""}],
        }
    ]
    [res] = improver.improve(line.orch.ctx, line.workspace, line.githost)
    assert res["status"] == "refused" and not [p for p in line.githost.prs.values() if "improver" in p["branch"]]


# ---------------------------------------------------------------- scorers


def test_scorers_on_a_clean_run_and_their_cost_is_separate(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive(line, answer="1. Arithmetic helpers\n2. members of the project")
    no_errors(line)
    rows = {r["scorer"]: r for r in line.con.execute("SELECT * FROM scores WHERE ticket = ?", (key,))}
    for name in ("stage_compliance", "verbosity", "spec_coverage", "redundant_tests", "pattern_conformance"):
        assert rows[name]["passed"], (name, rows[name]["reason"])
    assert "human_feedback" not in rows  # no review yet: n/a
    judge_cost = line.con.execute("SELECT SUM(cost_usd) FROM runs WHERE agent = 'scorer'").fetchone()[0]
    all_cost = line.con.execute("SELECT SUM(cost_usd) FROM runs WHERE ticket = ?", (key,)).fetchone()[0]
    assert judge_cost > 0 and abs(db.spent_usd(line.con, key) - (all_cost - judge_cost)) < 1e-9
    assert sum(r["cost_usd"] for r in rows.values()) > 0
    report = (line.f.path("runs.nosync") / key / "report.md").read_text()
    assert "| scorer |" not in report
    condensed = json.loads((line.f.path("runs.nosync") / key / "condensed.json").read_text())
    assert condensed["_size"]["condensed_chars"] < condensed["_size"]["raw_transcript_chars"]


def test_stage_compliance_fails_on_an_undeclared_transition(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive(line, answer="1. a\n2. b")
    with pytest.raises(IllegalTransition):
        line.orch.transition(line.orch.ticket(key), "intake")
    [r] = scoring.score_ticket(line.orch.ctx, line.tracker, key, only=["stage_compliance"])
    assert not r["passed"] and "undeclared transition" in r["reason"]


def test_backfill_rescores_every_past_run(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive(line, answer="1. a\n2. b")
    line.con.execute("DELETE FROM scores")
    out = scoring.backfill(line.orch.ctx, line.tracker, only=["verbosity"])
    assert out[key][0]["scorer"] == "verbosity" and score(line, key, "verbosity")
    assert line.con.execute("SELECT COUNT(*) FROM score_log WHERE scorer = 'verbosity'").fetchone()[0] == 2


# ---------------------------------------------------------------- after the merge: monitor, retro, metrics


def merged_ticket(build_line, review=None):
    line = build_line({("dev", "implement"): [dev(SUB)] + ([dev("\n# reviewed\n")] if review else [])})
    key = drive(line, answer="1. Arithmetic helpers\n2. members of the project")
    pr = line.githost.prs[1]
    line.clock.advance(2)
    if review:
        pr["review"], pr["comments"] = "CHANGES_REQUESTED", [review]
        line.tick()
        line.tick()
        line.clock.advance(1)
    pr["review"], pr["state"] = "APPROVED", "MERGED"
    line.tick()
    return line, key


def test_merge_scores_the_run_writes_lessons_and_watches_14_days(build_line):
    line, key = merged_ticket(build_line)
    no_errors(line)
    assert line.state(key) == "monitor"
    assert score(line, key, "human_feedback")["score"] == 1.0
    pending = line.con.execute("SELECT * FROM lessons WHERE source_ticket = ?", (key,)).fetchall()
    assert pending and all(r["status"] == "pending" for r in pending)
    assert any(r["answer"] == "members of the project" and r["creator"] == "alice" for r in pending)
    line.clock.advance(13 * 24)
    line.tick()
    assert line.state(key) == "monitor"
    line.clock.advance(2 * 24)
    line.tick()
    assert line.state(key) == "done"
    m = M.compute(line.con)
    assert m["merged"] == 1 and m["revert_rate"] == 0 and m["cost_per_merged_pr_usd"] > 0
    assert m["cycle_time_h"]["pr_to_first_review_h"] == 2.0 and m["human_touches_per_pr"] >= 3


def test_a_revert_within_14_days_is_recorded_demotes_trust_and_feeds_the_retro(build_line):
    line, key = merged_ticket(build_line)
    trust.set_level(line.con, "alice", "pilot-tasktracker", "L1", "test", line.clock(), line.f.spec.trust)
    line.githost.reverts[1] = {"title": f'Revert "[{key}] {TITLE}"', "url": "https://x/pull/9"}
    line.clock.advance(7)
    line.tick()
    assert line.state(key) == "done" and line.events("reverted")
    assert trust.get(line.con, "alice", "pilot-tasktracker", line.f.spec.trust, line.clock())["level"] == "L0"
    assert line.con.execute("SELECT 1 FROM lessons WHERE text LIKE '%reverted%'").fetchone()
    assert not score(line, key, "human_feedback")["passed"]
    assert M.compute(line.con)["revert_rate"] == 1.0


def test_linked_bug_tickets_are_recorded(build_line):
    line, key = merged_ticket(build_line)
    bug = line.tracker.create("FACT", "Totals wrong", f"Broken since {key}", "bob", "Bug").key
    line.clock.advance(7)
    line.tick()
    assert line.orch.ticket(key).flags["linked_bugs"] == [bug] and line.events("linked_bug")


def test_review_comments_count_against_human_feedback(build_line):
    line, key = merged_ticket(build_line, review="Please add a comment above sub().")
    no_errors(line)
    hf = score(line, key, "human_feedback")
    assert hf["score"] == 0.75 and "Please add a comment" in hf["evidence_json"]
    assert line.con.execute("SELECT 1 FROM lessons WHERE kind = 'review'").fetchone()


# ---------------------------------------------------------------- lessons


def test_lesson_lifecycle_pending_live_retired(line):
    ls = Lessons(line.con, line.f.spec.lessons)
    good, _ = ls.add("alice wants CSV exports with a header row", "clarify", 0, creator="alice", repo="r")
    bad, _ = ls.add("Always mention the weather in specs", "spec", 0, repo="r")
    dupe, created = ls.add("alice wants CSV exports with a header row", "clarify", 0, creator="alice", repo="r")
    assert dupe == good and not created
    for i in range(5):
        ticket = f"T-{i}"
        served = ls.retrieve(
            "export tasks to CSV for alice", ticket=ticket, agent="pm", now=i, creator="alice", repo="r"
        )
        ls.mark_used(bad, ticket, "pm", i)
        assert good in [s["id"] for s in served]
        ls.settle(ticket, {good}, i)
    st = {r["id"]: r["status"] for r in line.con.execute("SELECT id, status FROM lessons")}
    assert st[good] == "live" and st[bad] == "retired"
    # retired lessons are never served
    served = ls.retrieve("weather in specs", ticket="T-9", agent="pm", now=9, repo="r")
    assert bad not in [s["id"] for s in served]


def test_lessons_reach_the_next_ticket_within_the_token_budget(build_line):
    line, key = merged_ticket(build_line)
    k2 = line.ticket(title="Add a multiply helper", desc="We need mul(a, b) next to add(a, b) in the calc module.")
    line.tick()
    pm = [c for c in line.harness.calls if c.role == "pm" and c.inputs["ticket"]["key"] == k2][0]
    assert pm.inputs["lessons"] and sum(len(x["text"]) for x in pm.inputs["lessons"]) <= 4000
    assert line.con.execute("SELECT COUNT(*) FROM lesson_uses WHERE ticket = ?", (k2,)).fetchone()[0] >= 1


def test_hash_embedder_ranks_similar_text_higher():
    e = HashEmbedder()
    a, b, c = e.embed("export tasks as CSV"), e.embed("CSV export of the tasks"), e.embed("dark mode toggle")
    assert cosine(a, b) > cosine(a, c)


# ---------------------------------------------------------------- learned clarification (R5)

FILTER = "Filter tasks by status and priority"


def seed_history(line, level, work_type="small feature", creator="alice", n=1):
    spec = line.f.spec.clarification
    for i in range(n):
        line.con.execute(
            "INSERT INTO clarify_history (ticket, creator, repo, work_type, level, hits, total, corrected, at)"
            " VALUES (?, ?, 'pilot-tasktracker', ?, ?, 3, 3, 0, ?)",
            (f"OLD-{creator}-{i}", creator, work_type, level, line.clock() - DAY),
        )
    clarify.set_level(line.con, creator, "pilot-tasktracker", work_type, level, "seed", line.clock(), spec)


def seed_merged_module(line, files=("calc/__init__.py",)):
    plan = {"subtasks": [{"id": "S1", "title": "t", "owner": "dev", "files": list(files), "criteria": []}], "size": "S"}
    now = line.clock()
    line.con.execute(
        "INSERT INTO tickets (key, repo, title, creator, state, state_since, plan_json, created_at, updated_at)"
        " VALUES ('OLD-9', 'pilot-tasktracker', 'old', 'alice', 'done', ?, ?, ?, ?)",
        (now, json.dumps(plan), now, now),
    )


def confident_pm():
    return {
        "questions": [
            {
                "text": "Which fields should be available to filter by?",
                "predicted": "status and priority",
                "confidence": 0.85,
            },
            {
                "text": "Which users should be able to use this?",
                "predicted": "members of the project",
                "confidence": 0.9,
            },
        ]
    }


def tpm(sensitive=False):
    return {"questions": [], "work_type": "small feature", "size": "S", "sensitive": sensitive, "modules": ["calc"]}


def test_c0_new_creator_is_asked_everything(line):
    key = line.ticket(title=FILTER)
    line.tick()
    t = line.orch.ticket(key)
    assert t.flags["clarify_level"] == "C0" and "first small feature ticket" in t.flags["clarify_triggers"][0]
    assert line.state(key) == "awaiting-creator"


def test_c1_asks_only_the_blocker_and_assumes_the_rest(line):
    seed_history(line, "C1")
    key = line.ticket(title=FILTER)
    line.tick()
    t = line.orch.ticket(key)
    assert t.flags["clarify_level"] == "C1"
    asked = [q for q in line.bot_comments(key)[0].splitlines() if q[:2] in ("1.", "2.", "3.")]
    assert len(asked) == 1 and "What should the user see" in asked[0]
    assert len(t.flags["unanswered_assumed"]) == 2
    line.say(key, "1. only matching tasks")
    line.tick()
    spec = line.bot_comments(key)[-1]
    assert "Assumptions" in spec and "Which users should be able to use this" in spec


def test_c2_states_assumptions_from_lessons_and_skips_questions(make_line):
    line = make_line({("pm", "clarify"): [confident_pm()], ("tpm", "clarify"): [tpm()]})
    seed_history(line, "C2")
    seed_merged_module(line)
    Lessons(line.con, line.f.spec.lessons).add(
        "alice answered filters",
        "clarify",
        0,
        creator="alice",
        repo="pilot-tasktracker",
        question="Which fields should be available to filter by?",
        answer="status, priority and due date",
    )
    key = line.ticket(title=FILTER)
    line.tick()
    t = line.orch.ticket(key)
    assert t.flags["clarify_level"] == "C2" and line.state(key) == "awaiting-approval"
    assert ("clarify", "spec") in line.transitions(key)
    comments = line.bot_comments(key)
    assert len(comments) == 1 and comments[0].count("\n1.") == 1  # only the spec; no question round
    assert "status, priority and due date (from lesson L1)" in comments[0]
    # correcting one assumption at /approve drops the profile to C1, recorded in the run
    line.say(key, "Assumption 1 is wrong: only status.")
    line.tick()
    prof = clarify.get(line.con, "alice", "pilot-tasktracker", "small feature", line.f.spec.clarification, 0)
    assert prof["level"] == "C1" and line.events("assumption_corrected")
    assert line.orch.ticket(key).flags["assumptions_corrected"]
    line.say(key, "/approve")
    line.tick()
    s = scoring.score_ticket(line.orch.ctx, line.tracker, key, only=["assumption_accuracy"])[0]
    assert s["score"] == 0.5 and not s["passed"]


def test_c2_still_asks_when_the_ticket_touches_a_sensitive_path(make_line):
    line = make_line({("pm", "clarify"): [confident_pm()], ("tpm", "clarify"): [tpm(sensitive=True)]})
    seed_history(line, "C2")
    seed_merged_module(line)
    key = line.ticket(title=FILTER)
    line.tick()
    t = line.orch.ticket(key)
    assert t.flags["clarify_level"] == "C0" and "touches a sensitive path" in t.flags["clarify_triggers"]
    assert line.state(key) == "awaiting-creator"


def test_c2_drops_to_c1_behaviour_on_a_low_confidence_point(make_line):
    low = confident_pm()
    low["questions"][0]["confidence"] = 0.3
    line = make_line({("pm", "clarify"): [low], ("tpm", "clarify"): [tpm()]})
    seed_history(line, "C2")
    seed_merged_module(line)
    key = line.ticket(title=FILTER)
    line.tick()
    assert line.orch.ticket(key).flags["clarify_level"] == "C1" and line.state(key) == "awaiting-creator"


def test_ask_me_forces_questions(make_line):
    line = make_line({("pm", "clarify"): [confident_pm()], ("tpm", "clarify"): [tpm()]})
    seed_history(line, "C2")
    seed_merged_module(line)
    key = line.ticket(title=FILTER)
    line.say(key, "/ask-me")
    line.tick()
    assert line.orch.ticket(key).flags["clarify_level"] == "C0" and line.state(key) == "awaiting-creator"


def test_profile_levels_up_on_evidence_and_down_after_a_gap(line):
    spec = line.f.spec.clarification
    args = dict(creator="bob", repo="r", work_type="bug fix", spec=spec)
    for i in range(4):
        lvl = clarify.record_ticket(
            line.con, ticket=f"B-{i}", level="C0", hits=3, total=3, corrected_count=0, now=i, **args
        )
    assert lvl == "C1"
    for i in range(4, 7):
        lvl = clarify.record_ticket(
            line.con, ticket=f"B-{i}", level="C1", hits=3, total=3, corrected_count=0, now=i, **args
        )
    assert lvl == "C2"
    d = clarify.decide(
        line.con,
        creator="bob",
        repo="r",
        work_type="bug fix",
        sensitive=False,
        modules=[],
        questions=[],
        override=None,
        spec=spec,
        now=7 + 61 * DAY,
    )
    assert d.profile_level == "C1"  # 60 days without a ticket: one level down
    log = line.con.execute("SELECT why FROM clarify_log ORDER BY id").fetchall()
    assert "days without a ticket" in log[-1][0]
    # a falling hit rate steps down too
    lvl = clarify.record_ticket(line.con, ticket="B-9", level="C1", hits=0, total=20, corrected_count=0, now=8, **args)
    assert lvl == "C0"


def test_pinned_level_is_not_moved_automatically(line):
    spec = line.f.spec.clarification
    clarify.set_level(line.con, "carol", "r", "UI change", "C2", "pin", 0, spec, pin=True)
    assert clarify.step_down(line.con, "carol", "r", "UI change", "x", 1, spec) is None


# ---------------------------------------------------------------- CLI and Jira


def test_cli_metrics_lessons_and_clarify_level(factory_root, capsys):
    root = str(factory_root)
    assert main(["--root", root, "clarify-level", "alice", "pilot-tasktracker", "bug fix", "C1"]) == 0
    assert main(["--root", root, "clarify-level"]) == 0
    assert "C1 pinned" in capsys.readouterr().out
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    lid, _ = Lessons(con, f.spec.lessons).add("a lesson about tests", "implement", 0, repo="pilot-tasktracker")
    assert main(["--root", root, "lessons", "approve", str(lid)]) == 0
    assert main(["--root", root, "lessons", "list", "--status", "live"]) == 0
    assert "a lesson about tests" in capsys.readouterr().out
    assert main(["--root", root, "metrics", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["lessons"] == {"live": 1}
    assert main(["--root", root, "improve", "--dry-run"]) == 0
    assert "nothing to improve" in capsys.readouterr().out


def test_jira_linked_bugs_searches_by_key_and_date():
    seen = {}

    def handler(req):
        seen["jql"] = json.loads(req.content)["jql"]
        issue = {
            "key": "FACT-9",
            "fields": {
                "summary": "Broken",
                "description": None,
                "reporter": {"accountId": "a"},
                "assignee": None,
                "status": {"name": "To Do"},
                "issuetype": {"name": "Bug"},
                "project": {"key": "FACT"},
                "updated": "2026-12-01T10:00:00.000+0000",
            },
        }
        return httpx.Response(200, json={"issues": [issue]})

    jira = JiraTracker("https://x.atlassian.net", "e", "t", bot="b", transport=httpx.MockTransport(handler))
    [bug] = jira.linked_bugs("FACT-2", 1_800_000_000)
    assert bug.key == "FACT-9" and 'text ~ "\\"FACT-2\\""' in seen["jql"] and "issuetype = Bug" in seen["jql"]


def test_spec_coverage_needs_every_criterion_mapped_in_the_plan(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    key = drive(line, answer="1. a\n2. b")
    plan = json.loads(line.orch.ticket(key).plan_json)
    for s in plan["subtasks"]:
        s["criteria"] = [i for i in s["criteria"] if i != 2]
    line.con.execute("UPDATE tickets SET plan_json = ? WHERE key = ?", (json.dumps(plan), key))
    [r] = scoring.score_ticket(line.orch.ctx, line.tracker, key, only=["spec_coverage"])
    assert not r["passed"] and r["score"] < 1 and "criterion 2 is not mapped" in r["reason"]


def test_a_closed_improver_pr_frees_its_runs_for_a_new_proposal(build_line, tmp_path):
    line = build_line({("pm", "clarify"): [verbose_pm()], ("dev", "implement"): [dev(SUB)]})
    drive(line)
    factory_origin(line, tmp_path)
    [first] = improver.improve(line.orch.ctx, line.workspace, line.githost)
    [pr] = [p for p in line.githost.prs.values() if p["branch"] == first["branch"]]
    pr["state"] = "CLOSED"
    [second] = improver.improve(line.orch.ctx, line.workspace, line.githost)
    assert second["status"] == "open" and second["branch"] != first["branch"]
