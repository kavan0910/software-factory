"""What the first run on a real model turned up (Gemini, CSV export ticket)."""

from __future__ import annotations

import pytest
from test_build import SUB, dev, drive_to_implement
from test_phase8 import SEAL

from swfactory import db
from swfactory.config import load_factory
from swfactory.harness import HarnessContext, run_agent
from swfactory.harness.base import AgentOutputInvalid, RawResult, Usage


def test_qa_gets_the_repos_test_fixtures_when_it_seals(build_line):
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [dev(SUB)]})
    drive_to_implement(line)
    seal = next(c for c in line.harness.calls if (c.role, c.stage) == ("qa", "seal"))
    assert "import" in seal.inputs["fixtures"]["tests/test_calc.py"]


def test_changed_files_are_formatted_before_verify_and_nothing_else_is(build_line):
    line = build_line({("qa", "seal"): [SEAL], ("dev", "implement"): [dev(SUB)]})
    line.orch.f.spec.repos[next(iter(line.orch.f.spec.repos))].format = {
        "calc/*.py": "for f in {files}; do echo '# formatted' >> \"$f\"; done"
    }
    key = drive_to_implement(line)
    tree = line.workspace.worktree(key)
    assert (tree / "calc" / "__init__.py").read_text().endswith("# formatted\n")
    assert "# formatted" not in (tree / "tests" / "test_calc.py").read_text()
    assert line.events("format")


def test_a_reply_cut_off_at_the_output_limit_is_not_paid_for_twice(factory_root):
    f = load_factory(factory_root)
    calls = []

    class CutOff:
        name = "cut-off"

        def run(self, call, agent, model, system_prompt):
            calls.append(call)
            return RawResult(output={"_unparseable": "{", "_finish": "MAX_TOKENS"}, usage=Usage(model="m"))

    ctx = HarnessContext(f, db.connect(factory_root / "state.db"), CutOff())
    with pytest.raises(AgentOutputInvalid, match="max_output_tokens"):
        run_agent(ctx, ticket="FACT-1", role="pm", stage="clarify", inputs={})
    assert len(calls) == 1
