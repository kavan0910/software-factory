"""Phase 4: benchmarks on our own tickets. The plan's "done when": a cost-versus-quality scatter compares at least 2
model setups for the implement stage. Also: cases pinned to the pre-merge commit with the accepted tests as the
oracle, isolated replays, per-stage suites, the improver gate, promotion, and the second harness (claude -p).
"""

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from test_build import SUB, dev
from test_phase3 import drive, factory_origin, merged_ticket, show, verbose_pm

from swfactory import bench, improver
from swfactory.cli import main
from swfactory.harness import HarnessContext, run_agent
from swfactory.harness.fake import FakeHarness
from swfactory.harness.real import ClaudeCliHarness


def harness_for(scripts: dict | None = None):
    """A fresh scripted model per replay. `scripts` maps a variant name to its Dev output (test-only)."""

    def make(g, v):
        out = (scripts or {}).get(v.name, dev(SUB))
        return FakeHarness({("dev", "implement"): [out]})

    return make


def make_case(build_line):
    line, key = merged_ticket(build_line)
    case = bench.build_case(line.f, line.con, line.githost, line.workspace, key)
    bench.save_case(line.f, case)
    return line, key, case


def live_counts(line):
    return {
        t: line.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        for t in ("tickets", "scores", "lessons", "events", "transitions")
    }


# ---------------------------------------------------------------- the done-when


def test_phase4_done_when_scatter_compares_model_setups_for_implement(build_line):
    line, key, case = make_case(build_line)
    before = live_counts(line)
    data = bench.run_suite(line.f, line.con, "implement-models", harness_for=harness_for())
    s = data["summary"]
    assert set(s) == {"current", "dev-sonnet", "dev-haiku"} and data["stage"] == "implement"
    # the scripted model gives the same output at each tier: same quality, cost by tier price
    assert {v["quality"] for v in s.values()} == {1.0}
    assert (
        s["current"]["cost_per_case_usd"] > s["dev-sonnet"]["cost_per_case_usd"] > s["dev-haiku"]["cost_per_case_usd"]
    )
    assert data["scripted"] and [v["models"]["dev"] for v in data["variants"]] == ["opus", "sonnet", "haiku"]
    html = Path(data["report"]).read_text()
    assert html.count('class="pt"') == 3 and "cost per case" in html and "Scripted model" in html
    assert "Table view" in html
    # replays never touch the live factory
    assert live_counts(line) == before
    assert line.con.execute("SELECT COUNT(*) FROM bench_results WHERE run_id = ?", (data["run_id"],)).fetchone()[0] == 3


def test_case_is_pinned_before_the_merge_with_the_accepted_tests_as_oracle(build_line):
    line, key, case = make_case(build_line)
    assert case["oracle_tests"] == ["tests/test_sub.py"] and "calc/__init__.py" in case["changed_files"]
    assert case["base_sha"] != case["oracle_sha"]
    assert "def sub" not in line.workspace.show(str(line.origin), case["base_sha"], "calc/__init__.py")
    assert case["spec"]["criteria"] and case["answers"]
    saved = (line.f.root / "benchmarks" / "cases" / f"{key.lower()}.yaml").read_text()
    assert saved.startswith("# Benchmark case") and bench.check_definitions(line.f) == []


def test_the_oracle_separates_working_from_broken_code_and_never_reaches_the_dev(build_line):
    line, key, case = make_case(build_line)
    calls = []

    def make(g, v):
        out = dev(SUB) if v.name == "current" else {"edits": [], "summary": "nothing"}
        h = FakeHarness({("dev", "implement"): [out] * 3})
        calls.append(h)
        return h

    data = bench.run_suite(line.f, line.con, "implement-models", harness_for=make, variants=["current", "dev-haiku"])
    s = data["summary"]
    assert s["current"]["quality"] == 1.0 and s["dev-haiku"]["quality"] == 0.0
    broken = next(r for r in data["results"] if r["variant"] == "dev-haiku")
    assert broken["detail"]["oracle"]["unit"] == "FAIL" and broken["detail"]["rework_loops"] == 3
    for h in calls:
        for c in h.calls:
            assert "tests/test_sub.py" not in json.dumps(c.inputs.get("files", {}))
    assert bench.winner(data) == "current"


@pytest.mark.parametrize("suite", ["clarify-models", "spec-models", "foreman-models", "review-models"])
def test_cheap_stage_suites(build_line, suite):
    line, key, case = make_case(build_line)
    data = bench.run_suite(line.f, line.con, suite)
    assert all(0 <= v["quality"] <= 1 for v in data["summary"].values())
    assert len(data["summary"]) == len(bench.load_suite(line.f, suite).variants)
    costs = [v["cost_per_case_usd"] for v in data["summary"].values()]
    assert all(c > 0 for c in costs)


def test_clarify_replay_grades_predictions_against_the_creators_real_answers(build_line):
    line, key, case = make_case(build_line)
    data = bench.run_suite(line.f, line.con, "clarify-models", variants=["current"])
    d = data["results"][0]["detail"]
    # two answered questions; the scripted PM predicted 'members of the project' but not 'Arithmetic helpers'
    assert d["prediction_hits"] == "1/2" and d["verbosity"] == 1.0


# ---------------------------------------------------------------- promote


def test_promote_refuses_scripted_results_and_opens_a_pr_otherwise(build_line, tmp_path):
    line, key, case = make_case(build_line)
    data = bench.run_suite(line.f, line.con, "implement-models", harness_for=harness_for())
    run_dir = Path(data["report"]).parent
    res = bench.promote(line.f, line.con, run_dir, line.workspace, line.githost)
    assert res["status"] == "refused" and res["winner"] == "dev-haiku"
    origin = factory_origin(line, tmp_path)
    res = bench.promote(line.f, line.con, run_dir, line.workspace, line.githost, allow_fake=True)
    assert res["status"] == "open"
    assert "model: haiku" in show(origin, res["branch"], "factory/agents/dev.yaml")
    [pr] = [p for p in line.githost.prs.values() if p["branch"] == res["branch"]]
    assert "dev-haiku" in pr["body"] and "| current |" in pr["body"]


# ---------------------------------------------------------------- the improver gate


def test_improver_pr_gets_a_benchmark_gate_verdict(build_line, tmp_path):
    line, key, case = make_case(build_line)
    line.harness.script[("pm", "clarify")] = [verbose_pm()]
    line.harness.script[("dev", "implement")] = [dev(SUB)]
    drive(line)
    factory_origin(line, tmp_path)
    [res] = improver.improve(line.orch.ctx, line.workspace, line.githost, only="verbosity")
    assert res["status"] == "open" and res["gate"]["pass"]
    assert set(res["gate"]["stages"]) == {"clarify", "spec"}  # the brevity skill is used by the PM and TPM
    [pr] = [p for p in line.githost.prs.values() if p["branch"] == res["branch"]]
    body = pr["body"]  # the verdict is in the PR from the start, not a later comment (LRN-1)
    assert "Benchmark gate: **PASS**" in body and "| clarify |" in body and "Scripted model" in body
    assert pr["draft"] is False  # only a passing gate opens a ready PR


def test_gate_fails_a_change_that_raises_cost_too_much(build_line, tmp_path):
    line, key, case = make_case(build_line)
    main_root = line.f.root
    branch_root = tmp_path / "branch"
    subprocess.run(["cp", "-R", str(main_root), str(branch_root)], check=True)
    skill = branch_root / "skills" / "brevity" / "SKILL.md"
    skill.write_text(skill.read_text() + "\n" + "Keep it short. " * 2000)
    v = bench.gate(line.f, line.con, main_root, branch_root, ["skills/brevity/SKILL.md"])
    assert not v["pass"] and v["stages"]["clarify"]["cost_change"] > 0.10
    assert "**FAIL**" in bench.gate_comment(v, line.f)


def test_stages_touched_by_a_definition_change(line):
    f = line.f
    assert bench.stages_touched(f, ["skills/tdd/SKILL.md"]) == ["implement"]  # the Dev's skill: replay the build
    assert bench.stages_touched(f, ["agents/qa.yaml"]) == ["review"]
    assert bench.stages_touched(f, ["agents/lead.yaml"]) == ["plan"]
    assert bench.stages_touched(f, ["stages/blueprint.yaml"]) == list(bench.CHEAP)
    assert bench.stages_touched(f, ["scorers/verbosity.yaml"]) == []


# ---------------------------------------------------------------- definitions


def test_variants_are_checked_against_the_definition(line):
    f = line.f
    with pytest.raises(ValueError, match="no model tier"):
        bench.apply_variant(f, bench.VariantSpec(name="x", models={"dev": "gpt"}))
    with pytest.raises(ValueError, match="has no skill"):
        bench.apply_variant(f, bench.VariantSpec(name="x", drop_skills={"dev": ["nope"]}))
    g = bench.apply_variant(f, bench.load_variant(f, "dev-no-tdd"))
    assert "tdd" not in g.agents["dev"].skills and "tdd" in f.agents["dev"].skills  # a copy, never the live one
    (f.root / "benchmarks" / "suites" / "broken.yaml").write_text("name: broken\nstage: spec\nvariants: [nope]\n")
    assert any("broken.yaml" in p for p in bench.check_definitions(f))


def test_cli_bench_list_and_validate(factory_root, capsys):
    assert main(["--root", str(factory_root), "bench", "list"]) == 0
    out = capsys.readouterr().out
    assert "suite implement-models" in out and "variants current, dev-sonnet, dev-haiku" in out
    assert main(["--root", str(factory_root), "validate"]) == 0


# ---------------------------------------------------------------- the second harness


def test_claude_cli_harness_behind_the_same_interface(line, tmp_path):
    """A stub `claude` binary records its arguments and answers like `claude -p --output-format json`."""
    log = tmp_path / "args.json"
    stub = tmp_path / "claude"
    reply = {
        "result": json.dumps({"questions": [], "notes": "nothing to ask"}),
        "usage": {"input_tokens": 1200, "output_tokens": 40, "cache_read_input_tokens": 300},
        "total_cost_usd": 0.0042,
        "duration_ms": 900,
    }
    stub.write_text(
        "#!/usr/bin/env python3\nimport json, sys\n"
        f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        f"print(json.dumps({reply!r}))\n"
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    h = ClaudeCliHarness(allow_real_calls=True, binary=str(stub))
    ctx = HarnessContext(factory=line.f, con=line.con, harness=h)
    out, usage = run_agent(ctx, ticket="CLI-1", role="pm", stage="clarify", inputs={"ticket": {"title": "t"}})
    assert out.notes == "nothing to ask" and usage.cost_usd == 0.0042 and usage.tokens_cached == 300
    args = json.loads(log.read_text())
    assert args[0] == "-p" and args[args.index("--model") + 1] == "claude-sonnet-5-5"
    assert args[args.index("--output-format") + 1] == "json" and args[args.index("--tools") + 1] == ""
    assert "--no-session-persistence" in args and "--max-budget-usd" in args and "--system-prompt" in args
    # nothing of the operator's own setup reaches the agent
    assert args[args.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in args
    assert "--disable-slash-commands" in args
    row = line.con.execute("SELECT harness, cost_usd FROM runs WHERE ticket = 'CLI-1'").fetchone()
    assert tuple(row) == ("claude-cli", 0.0042)
    assert os.access(stub, os.X_OK)


def test_implement_quality_is_decided_by_the_suites_holding_the_accepted_tests():
    cmds = {"backend": "cd backend && uv run pytest -q", "frontend": "cd frontend && npm test"}
    oracle = ["backend/tests/test_task_summary.py"]
    assert bench.implement_quality(cmds, {"backend": True, "frontend": True}, oracle) == (1.0, ["backend"])
    assert bench.implement_quality(cmds, {"backend": False, "frontend": True}, oracle)[0] == 0.0  # no partial credit
    assert bench.implement_quality(cmds, {"backend": True, "frontend": False}, oracle)[0] == 0.5  # a regression


def test_gate_never_says_pass_when_it_replayed_nothing(line):
    v = bench.gate(line.f, line.con, line.f.root, line.f.root, ["scorers/verbosity.yaml"])
    assert v["pass"] is None and not v["evaluated"]
    comment = bench.gate_comment(v, line.f)
    assert "PASS" not in comment and "not evaluated" in comment


def test_gate_replays_implement_for_a_dev_skill_change(build_line, tmp_path):
    line, key, case = make_case(build_line)
    branch_root = tmp_path / "branch"
    subprocess.run(["cp", "-R", str(line.f.root), str(branch_root)], check=True)
    skill = branch_root / "skills" / "tdd" / "SKILL.md"
    skill.write_text(skill.read_text() + "\n- One test per behaviour.\n")
    v = bench.gate(line.f, line.con, line.f.root, branch_root, ["skills/tdd/SKILL.md"], harness_for=harness_for())
    assert list(v["stages"]) == ["implement"] and v["pass"]
    assert v["stages"]["implement"]["branch"]["quality"] == 1.0


def test_spend_cap_applies_to_gate_runs_with_a_real_harness(line, tmp_path):
    case = {"key": "X-1", "repo": "pilot-tasktracker", "title": "t", "spec": {"criteria": []}, "plan": {}}
    (line.f.root / "benchmarks" / "cases").mkdir(parents=True, exist_ok=True)
    (line.f.root / "benchmarks" / "cases" / "x-1.yaml").write_text(json.dumps(case))
    real = line.f.model_copy(deep=True)
    real.spec.harness.default = "sdk"
    line.f.spec.benchmarks.spend_cap_usd = 0.0
    with pytest.raises(bench.OverSpendCap):
        bench.run_suite(line.f, line.con, "", stage="spec", definitions={"main": real, "branch": real})
