"""Phase 8: sealed acceptance scenarios (R6.4) and hooks (R6.7), on the fixture repo with a local runner.

The plan's "done when": a Dev change that passes the visible tests but breaks a sealed scenario is caught at verify,
and a hook blocks a migration without a TPM note.
"""

import json
import subprocess
from pathlib import Path

import yaml
from conftest import Line
from test_build import SUB, dev, drive_to_implement

from swfactory import db
from swfactory import hooks as H
from swfactory.config import load_factory, validate

SENTINEL = "ZEBRA_SENTINEL_7731"  # a token only the sealed scenario contains
SEALED = (
    f"# {SENTINEL}\nimport unittest\n\nfrom calc import sub\n\n\nclass SealedSub(unittest.TestCase):\n"
    "    def test_negative_result(self):\n        self.assertEqual(sub(0, 4), -4)\n\n"
    "    def test_larger_first(self):\n        self.assertEqual(sub(10, 3), 7)\n"
)
TAILORED = "\n\ndef sub(a, b):\n    return abs(a - b)\n"  # passes the visible sub(5, 3) == 2, breaks sub(0, 4)
SEAL = {"scenarios": [{"criterion": 1, "name": "test_sealed_sub.py", "content": SEALED}]}
MIGRATION = {"path": "migrations/0002_add_sub_log.py", "action": "write", "content": "ADD_COLUMN = 'sub_log'\n"}
NOTE = "/tpm-note Rollout: ship the migration first; no backfill; roll back by dropping the sub_log column."


def dev_calls(line) -> list:
    return [c for c in line.harness.calls if c.role == "dev"]


def gate_runs(line, key) -> list[dict]:
    """Transition hook runs only (the factory-level no-secrets hook also runs on every edit)."""
    return [r for r in H.runs(line.con, key) if r["event"] == "transition"]


def git_tree(origin, branch: str) -> list[str]:
    out = subprocess.run(["git", "ls-tree", "-r", "--name-only", branch], cwd=origin, capture_output=True, text=True)
    return out.stdout.split()


# ---------------------------------------------------------------- sealed scenarios


def test_phase8_done_when_sealed_scenario_catches_a_change_that_passes_the_visible_tests(build_line):
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [dev(TAILORED), dev(SUB)]})
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"

    # Sealed before the Dev started: QA's seal call comes before the first Dev call, and the digest is on record.
    order = [(c.role, c.stage) for c in line.harness.calls]
    assert order.index(("qa", "seal")) < order.index(("dev", "implement"))
    sealed = line.orch.ticket(key).flags["sealed"]
    assert sealed["status"] == "sealed" and sealed["count"] == 1 and len(sealed["digest"]) == 64
    assert line.events("sealed")[0]["at"] <= line.events("agent_run")[-1]["at"]

    # Caught at verify: the visible suites were green, the sealed scenario failed, and the Dev went round once more.
    run = line.f.path(line.f.spec.paths.runs) / key
    first = json.loads((run / "verify-1.json").read_text())
    assert all(s["ok"] for s in first["suites"])
    assert first["sealed"]["status"] == "ran" and first["sealed"]["passed"] == 0
    assert ("verify", "implement") in line.transitions(key)
    second = json.loads((run / "verify-2.json").read_text())
    assert second["sealed"]["passed"] == second["sealed"]["total"] == 1

    # Dev's context never includes the scenarios: no Dev input carries the sentinel or the hidden cases.
    calls = dev_calls(line)
    assert len(calls) == 2
    for c in calls:
        blob = json.dumps(c.inputs)
        assert SENTINEL not in blob and "sub(0, 4)" not in blob and "test_sealed_sub" not in blob
    ev = calls[1].inputs["failing_evidence"]
    assert ev == [e for e in ev if e["check"] == "sealed scenario (criterion 1)"] and "criterion 1" in ev[0]["check"]
    assert "stays hidden" in ev[0]["output_tail"]

    # Never committed: the scenarios are gone from the worktree and absent from the pushed branch and the PR.
    tree = line.workspace.worktree(key)
    assert not (tree / "tests" / "sealed").exists()
    assert not [f for f in git_tree(line.origin, f"factory/{key}") if "sealed" in f]
    assert SENTINEL not in json.dumps(line.githost.prs)
    # The verify summary holds pass/fail per scenario only, never the scenario text or the runner's output.
    assert SENTINEL not in (run / "verify-1.json").read_text()
    # Metrics: one ticket ran sealed scenarios, it failed the first time and was caught.
    from swfactory import metrics

    m = metrics.compute(line.con)
    assert m["sealed"] == {"tickets": 1, "first_try_pass_rate": 0.0, "tickets_caught": 1}


def test_sealed_scenarios_fail_closed_when_changed_after_sealing(build_line):
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [dev(SUB)]})
    db.set_control(line.con, "hold", "verify")
    key = drive_to_implement(line)
    assert line.state(key) == "verify"
    store = line.f.path(line.f.spec.paths.runs) / key / "sealed"
    (store / "test_sealed_sub.py").write_text("import unittest\n")  # weakened after sealing
    db.set_control(line.con, "hold", "")
    line.tick()
    assert line.state(key) == "escalated"
    assert line.events("sealed_tampered")
    assert "integrity check" in line.bot_comments(key)[-1]


def test_dev_cannot_write_into_the_sealed_dir(build_line):
    sneaky = dev(SUB)
    sneaky["edits"].append({"path": "tests/sealed/test_sealed_sub.py", "action": "write", "content": "pass\n"})
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [sneaky, dev(SUB)]})
    key = drive_to_implement(line)
    line.tick()  # a rejected change is retried on the next tick, with the rejection as evidence
    assert line.state(key) == "awaiting-review"
    rejected = line.events("edit_rejected")
    assert rejected and "reserved for sealed scenarios" in json.loads(rejected[0]["detail"])["error"]


def test_no_scenarios_or_no_sealed_command_is_recorded_not_fatal(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})  # the fake QA writes no scenarios
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    assert line.orch.ticket(key).flags["sealed"]["status"] == "none"
    assert line.orch.ticket(key).flags["verify"]["sealed"]["status"] == "none"


# ---------------------------------------------------------------- hooks


def with_hooks(factory_root, repo_hooks=(), factory_hooks=None):
    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["repos"]["pilot-tasktracker"]["hooks"] = list(repo_hooks)
    if factory_hooks is not None:
        cfg["hooks"] = factory_hooks
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))


MIGRATION_HOOK = {
    "name": "migration-needs-tpm-note",
    "trigger": {"transition": True, "to": "verify"},
    "paths": ["*migrations/*", "*alembic/versions/*"],
    "run": "python3 {factory}/hooks/require_tpm_note.py",
}


def test_phase8_done_when_a_hook_blocks_a_migration_without_a_tpm_note(factory_root):
    with_hooks(factory_root, [MIGRATION_HOOK])
    change = dev(SUB)
    change["edits"].append(MIGRATION)
    line = Line(factory_root, {("dev", "implement"): [change]}, hold=())
    key = drive_to_implement(line)

    # Blocked: the move to verify did not happen, the block is recorded, and the creator is not pinged.
    assert line.state(key) == "implement"
    block = line.orch.ticket(key).flags["hook_block"]
    assert block["from"] == "implement" and block["to"] == "verify" and block["hooks"] == ["migration-needs-tpm-note"]
    runs = gate_runs(line, key)
    assert runs[0]["hook"] == "migration-needs-tpm-note" and not runs[0]["ok"] and runs[0]["scope"].startswith("repo:")
    assert "no TPM note" in runs[0]["output"] and line.events("hook_blocked")
    assert "Held at implement" in line.bot_comments(key)[-1]
    assert ("implement", "verify") not in line.transitions(key)

    # Waiting is free: more ticks run no hook and no agent, and the Dev is never billed twice.
    line.tick()
    line.tick()
    assert line.state(key) == "implement" and len(dev_calls(line)) == 1 and len(gate_runs(line, key)) == 1

    # A TPM note unblocks it: the same move is retried (its hook runs again and passes), not the Dev.
    line.say(key, NOTE)
    line.tick()
    assert line.state(key) == "awaiting-review"
    assert len(dev_calls(line)) == 1
    runs = gate_runs(line, key)
    assert runs[0]["ok"] and len(runs) == 2
    assert "hook_block" not in line.orch.ticket(key).flags
    assert line.orch.ticket(key).flags["tpm_note_by"] == "alice"
    from swfactory import metrics

    assert metrics.compute(line.con)["hooks"]["migration-needs-tpm-note"] == {"runs": 2, "blocked": 1}


def test_tpm_migration_note_lets_the_migration_through_first_time(factory_root):
    with_hooks(factory_root, [MIGRATION_HOOK])
    change = dev(SUB)
    change["edits"].append(MIGRATION)
    tpm = {
        "work_type": "data/migration",
        "size": "S",
        "migration_note": "Run the migration first, no backfill; roll back by dropping the column.",
    }
    line = Line(factory_root, {("dev", "implement"): [change], ("tpm", "clarify"): [tpm]}, hold=())
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review"
    assert [r["ok"] for r in gate_runs(line, key)] == [True]


def test_hook_does_not_fire_when_no_changed_file_matches_its_paths(factory_root):
    with_hooks(factory_root, [MIGRATION_HOOK])
    line = Line(factory_root, {("dev", "implement"): [dev(SUB)]}, hold=())
    key = drive_to_implement(line)
    assert line.state(key) == "awaiting-review" and gate_runs(line, key) == []


def test_retry_without_a_fix_blocks_again_and_records_both(factory_root):
    with_hooks(factory_root, [MIGRATION_HOOK])
    change = dev(SUB)
    change["edits"].append(MIGRATION)
    line = Line(factory_root, {("dev", "implement"): [change]}, hold=())
    key = drive_to_implement(line)
    assert "retry queued" in line.orch.retry_hooks(key)
    line.tick()
    assert line.state(key) == "implement"
    assert [r["ok"] for r in gate_runs(line, key)] == [False, False]
    assert len(line.events("hook_blocked")) == 2 and len(dev_calls(line)) == 1


def test_tool_hook_rejects_an_edit_that_writes_a_secret(factory_root):
    leak = dev(SUB)
    leak["edits"].append(
        {"path": "calc/config.py", "action": "write", "content": "KEY = '''-----BEGIN RSA PRIVATE KEY-----\nabc\n'''\n"}
    )
    line = Line(factory_root, {("dev", "implement"): [leak, dev(SUB)]}, hold=())  # factory-level no-secrets hook
    key = drive_to_implement(line)
    line.tick()
    assert line.state(key) == "awaiting-review"
    blocked = [r for r in H.runs(line.con, key) if not r["ok"]]
    assert blocked and blocked[0]["hook"] == "no-secrets" and blocked[0]["detail"]["path"] == "calc/config.py"
    ev = dev_calls(line)[1].inputs["failing_evidence"]
    assert "no-secrets hook rejected the edit to calc/config.py" in ev[0]["output_tail"]
    assert not (line.workspace.worktree(key) / "calc" / "config.py").exists()


def test_moves_into_global_states_are_never_blocked(factory_root):
    with_hooks(factory_root, factory_hooks=[{"name": "always-fail", "trigger": {"transition": True}, "run": "exit 1"}])
    line = Line(factory_root)
    key = line.ticket()
    line.tick()
    assert line.state(key) == "intake"  # intake -> clarify is blocked by the catch-all hook
    assert line.orch.ticket(key).flags["hook_block"]["to"] == "clarify"
    line.orch.transition(line.orch.ticket(key), "escalated", why="a person takes over")
    assert line.state(key) == "escalated"


def test_hook_config_is_validated(factory_root):
    with_hooks(
        factory_root,
        factory_hooks=[
            {"name": "bad-state", "trigger": {"transition": True, "to": "nowhere"}, "run": "true"},
            {"name": "both", "trigger": {"transition": True, "tool": "edit"}, "run": "true"},
            {"name": "bad-tool", "trigger": {"tool": "bash"}, "run": "true"},
        ],
    )
    problems = validate(factory_root)
    assert any("state 'nowhere'" in p for p in problems)
    assert any("exactly one of" in p for p in problems)
    assert any("tool 'bash'" in p for p in problems)


def test_the_shipped_definition_declares_both_hooks(knows, secures):
    f = load_factory(Path(__file__).resolve().parents[1])
    assert [h.name for h in f.spec.hooks] == ["no-secrets"]
    assert [h.name for h in f.spec.repos["pilot-tasktracker"].hooks] == ["migration-needs-tpm-note"]
    assert f.agents["qa"].outputs["seal"] == "SealedScenarios"


def test_operator_sees_the_block_and_clears_it_with_a_tpm_note(factory_root):
    from swfactory.service import Operator

    with_hooks(factory_root, [MIGRATION_HOOK])
    change = dev(SUB)
    change["edits"].append(MIGRATION)
    line = Line(factory_root, {("dev", "implement"): [change]}, hold=())
    key = drive_to_implement(line)
    ops = Operator(line.f, line.con, line.tracker, clock=line.clock)
    view = ops.hooks()
    assert [b["key"] for b in view["held"]] == [key]
    assert {h["name"] for h in view["declared"]} == {"no-secrets", "migration-needs-tpm-note"}
    assert ops.status(key)["held_by_hook"]["to"] == "verify"
    assert ops.status(key)["sealed"]["status"] == "none"
    assert not ops.tpm_note(key, "  ")["ok"]
    assert ops.tpm_note(key, "Migrate first, no backfill, drop the column to roll back.", by="console")["retrying"]
    line.tick()
    assert line.state(key) == "awaiting-review" and ops.hooks()["held"] == []
    assert not ops.retry_hooks(key)["ok"]


def test_console_shows_the_hold_and_takes_a_tpm_note(factory_root):
    from fastapi.testclient import TestClient

    from swfactory.console.app import create_app

    with_hooks(factory_root, [MIGRATION_HOOK])
    change = dev(SUB)
    change["edits"].append(MIGRATION)
    line = Line(factory_root, {("dev", "implement"): [change]}, hold=())
    key = drive_to_implement(line)
    path = line.f.path(line.f.spec.paths.state_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    line.con.execute(f"VACUUM INTO '{path}'")
    api = TestClient(create_app(line.f.root))
    d = api.get(f"/api/tickets/{key}").json()
    assert d["flags"]["hook_block"]["to"] == "verify" and any(not r["ok"] for r in d["hook_runs"])
    assert api.get("/api/hooks").json()["held"][0]["key"] == key
    w = {"X-Factory": "1"}
    assert api.post(f"/api/tickets/{key}/tpm-note", json={"note": "x"}).status_code == 403  # write guard
    assert api.post(f"/api/tickets/{key}/tpm-note", json={"note": " "}, headers=w).status_code == 400
    r = api.post(f"/api/tickets/{key}/tpm-note", json={"note": "Migrate first; no backfill; drop to undo."}, headers=w)
    assert r.status_code == 200 and r.json()["retrying"]
    assert api.post("/api/tickets/NOPE-1/hooks/retry", headers=w).status_code == 404


def test_sealed_scenarios_run_from_the_seal_time_snapshot_not_the_worktree_profile(build_line):
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [dev(TAILORED), dev(SUB)]})
    db.set_control(line.con, "hold", "verify")
    key = drive_to_implement(line)
    assert line.state(key) == "verify"
    prof = line.workspace.worktree(key) / ".factory" / "profile.yaml"
    prof.write_text(prof.read_text().replace("python3 -m unittest -q {path}", "'true'"))  # try to switch them off
    db.set_control(line.con, "hold", "")
    line.tick()
    first = json.loads((line.f.path(line.f.spec.paths.runs) / key / "verify-1.json").read_text())
    assert first["sealed"]["passed"] == 0  # still caught: the command comes from the hashed manifest


def test_dev_edits_to_the_repo_profile_are_rejected(build_line):
    sneaky = dev(TAILORED)
    sneaky["edits"].append({"path": "./.factory/profile.yaml", "action": "write", "content": "name: x\ncommands: {}\n"})
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [sneaky, dev(SUB)]})
    key = drive_to_implement(line)
    line.tick()
    assert line.state(key) == "awaiting-review"
    err = json.loads(line.events("edit_rejected")[0]["detail"])["error"]
    assert "reserved for the factory's repo profile" in err


def test_after_a_tamper_escalation_a_resumed_ticket_is_sealed_afresh(build_line):
    line = build_line({("qa", "seal"): [SEAL, SEAL], ("dev", "implement"): [dev(SUB), dev(SUB)]})
    db.set_control(line.con, "hold", "verify")
    key = drive_to_implement(line)
    store = line.f.path(line.f.spec.paths.runs) / key / "sealed"
    (store / "test_sealed_sub.py").write_text("import unittest\n")
    db.set_control(line.con, "hold", "")
    line.tick()
    assert line.state(key) == "escalated" and "sealed" not in line.orch.ticket(key).flags
    assert [p.name for p in store.parent.glob("sealed-tampered-*")]  # kept for audit
    line.orch.resume(key)
    line.tick()
    line.say(key, "\n".join(f"{i}. yes" for i in range(1, 6)))
    line.tick()
    line.say(key, "/approve")
    line.tick()
    line.say(key, "/approve-plan")
    line.tick()
    assert line.state(key) == "awaiting-review"
    assert [c.stage for c in line.harness.calls if c.role == "qa"].count("seal") == 2
    assert line.orch.ticket(key).flags["verify"]["sealed"]["passed"] == 1


def test_a_new_spec_is_sealed_again_and_the_old_scenarios_set_aside(build_line):
    line = build_line({("qa", "seal"): [SEAL, SEAL], ("dev", "implement"): [dev(SUB)]})
    db.set_control(line.con, "hold", "verify")
    key = drive_to_implement(line)
    t = line.orch.ticket(key)
    line.con.execute("UPDATE tickets SET spec_json = ? WHERE key = ?", (t.spec_json.replace("}", " }", 1), key))
    line.con.execute("UPDATE tickets SET state = 'implement' WHERE key = ?", (key,))  # re-seal at the next implement
    db.set_control(line.con, "hold", "")
    line.tick()
    assert [c.stage for c in line.harness.calls if c.role == "qa"].count("seal") == 2
    assert list((line.f.path(line.f.spec.paths.runs) / key).glob("sealed-respec-*"))
