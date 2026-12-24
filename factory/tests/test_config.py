from pathlib import Path

import yaml

from swfactory.cli import main
from swfactory.config import load_factory, validate

ROOT = Path(__file__).resolve().parents[1]


def edit_yaml(path: Path, fn) -> None:
    data = yaml.safe_load(path.read_text())
    fn(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_repo_factory_definition_is_valid(knows, secures):
    assert validate(ROOT) == []
    f = load_factory(ROOT)
    assert {"pm", "tpm", "lead"} <= f.agents.keys()
    assert f.blueprint.start == "intake"


def test_cli_validate(knows, secures, capsys):
    assert main(["--root", str(ROOT), "validate"]) == 0
    assert "factory validate: OK" in capsys.readouterr().out


def test_blueprint_allows_only_declared_and_global_moves(knows, secures):
    bp = load_factory(ROOT).blueprint
    assert bp.allowed("intake", "clarify")
    assert not bp.allowed("intake", "pr")  # skipping the line is rejected
    assert not bp.allowed("clarify", "implement")
    assert bp.allowed("plan", "over-budget")  # global states from any non-terminal state
    assert not bp.allowed("done", "blocked")


def test_undeclared_and_unreachable_states_are_reported(factory_root):
    bp = factory_root / "stages" / "blueprint.yaml"
    edit_yaml(bp, lambda d: d["transitions"].append({"from": "plan", "to": "nowhere"}))
    edit_yaml(bp, lambda d: d["states"].__setitem__("orphan", {"desc": "never reached"}))
    problems = validate(factory_root)
    assert any("undeclared state 'nowhere'" in p for p in problems)
    assert any("'orphan' is unreachable" in p for p in problems)


def test_agent_references_are_checked(factory_root):
    edit_yaml(factory_root / "agents" / "pm.yaml", lambda d: d.update(tools=["jira-api"], skills=["nope"], model="gpt"))
    problems = "\n".join(validate(factory_root))
    assert "tool 'jira-api' is not in the registry" in problems
    assert "skill 'nope' has no" in problems
    assert "model 'gpt' is not in factory.yaml models" in problems


def test_budget_soft_must_be_below_hard(factory_root):
    edit_yaml(factory_root / "factory.yaml", lambda d: d.update(budget_usd={"soft": 30, "hard": 15}))
    assert any("soft must be below" in p for p in validate(factory_root))


def test_jira_tracker_needs_a_site(factory_root):
    edit_yaml(factory_root / "factory.yaml", lambda d: d["tracker"].update(kind="jira"))
    assert any("tracker.kind is jira" in p for p in validate(factory_root))


def test_unknown_keys_are_rejected(factory_root):
    edit_yaml(factory_root / "factory.yaml", lambda d: d.update(colour="blue"))
    assert any("colour" in p for p in validate(factory_root))
