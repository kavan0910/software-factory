import json

import pytest

from swfactory import db
from swfactory.config import load_factory
from swfactory.harness import AgentOutputInvalid, HarnessContext, OverBudget, RealCallsDisabled, run_agent
from swfactory.harness.base import AgentCall
from swfactory.harness.fake import FakeHarness
from swfactory.harness.real import ClaudeCliHarness, SdkHarness, parse_json_object
from swfactory.schemas import Questions

GOOD = {"questions": [{"text": "Which fields can be filtered?", "predicted": "status", "confidence": 0.5}]}


def ctx_for(root, script=None):
    f = load_factory(root)
    return HarnessContext(factory=f, con=db.connect(":memory:"), harness=FakeHarness(script))


def test_run_agent_records_everything(factory_root):
    ctx = ctx_for(factory_root)
    out, usage = run_agent(
        ctx,
        ticket="FACT-1",
        role="pm",
        stage="clarify",
        inputs={"ticket": {"title": "Filter tasks", "description": ""}},
    )
    assert isinstance(out, Questions) and usage.cost_usd > 0
    row = ctx.con.execute("SELECT * FROM runs").fetchone()
    assert (row["agent"], row["attempt"], row["status"], row["model"]) == ("pm", 1, "ok", "claude-sonnet-5-5")
    run_dir = factory_root / "runs.nosync" / "FACT-1" / "pm" / "1"
    for name in ("input.json", "system_prompt.md", "transcript.jsonl", "usage.json", "output.json"):
        assert (run_dir / name).exists(), name
    assert "Brevity" in (run_dir / "system_prompt.md").read_text()  # skills are part of the prompt


def test_schema_error_is_retried_once(factory_root):
    ctx = ctx_for(factory_root, {("pm", "clarify"): [{"questions": "nope"}, GOOD]})
    out, _ = run_agent(ctx, ticket="FACT-1", role="pm", stage="clarify", inputs={})
    assert out.questions[0].text.startswith("Which")
    statuses = [r["status"] for r in ctx.con.execute("SELECT status FROM runs ORDER BY id")]
    assert statuses == ["invalid-output", "ok"]


def test_two_schema_errors_fail(factory_root):
    ctx = ctx_for(factory_root, {("pm", "clarify"): [{"x": 1}, {"y": 2}]})
    with pytest.raises(AgentOutputInvalid):
        run_agent(ctx, ticket="FACT-1", role="pm", stage="clarify", inputs={})


def test_budget_is_enforced_before_and_after_a_call(factory_root):
    ctx = ctx_for(factory_root)
    ctx.con.execute(
        "INSERT INTO runs (ticket, agent, stage, attempt, harness, model, cost_usd, status, path,"
        " started_at) VALUES ('FACT-1', 'pm', 'clarify', 1, 'fake', 'm', 31, 'ok', '', 0)"
    )
    with pytest.raises(OverBudget):
        run_agent(ctx, ticket="FACT-1", role="pm", stage="clarify", inputs={})
    assert ctx.con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1  # no call was made


def test_soft_budget_is_flagged_once(factory_root):
    ctx = ctx_for(factory_root)
    ctx.con.execute(
        "INSERT INTO runs (ticket, agent, stage, attempt, harness, model, cost_usd, status, path,"
        " started_at) VALUES ('FACT-1', 'pm', 'clarify', 1, 'fake', 'm', 14.9999, 'ok', '', 0)"
    )
    run_agent(ctx, ticket="FACT-1", role="pm", stage="clarify", inputs={"ticket": {"title": "x"}})
    run_agent(ctx, ticket="FACT-1", role="tpm", stage="clarify", inputs={"ticket": {"title": "x"}})
    assert ctx.con.execute("SELECT COUNT(*) FROM events WHERE kind = 'budget_soft'").fetchone()[0] == 1


def test_real_harnesses_refuse_while_real_calls_are_disabled(factory_root):
    f = load_factory(factory_root)
    call = AgentCall("FACT-1", "pm", "clarify", 1, {}, Questions)
    for h in (SdkHarness(allow_real_calls=False), ClaudeCliHarness(allow_real_calls=False)):
        with pytest.raises(RealCallsDisabled):
            h.run(call, f.agents["pm"], f.model_for("pm"), "prompt")


def test_json_reply_parsing():
    assert parse_json_object('Sure:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('noise {"b": [1, 2]} trailing') == {"b": [1, 2]}
    with pytest.raises(ValueError):
        parse_json_object("no json here")


def test_fake_usage_is_priced_at_model_rates(factory_root):
    ctx = ctx_for(factory_root)
    _, u = run_agent(
        ctx, ticket="FACT-1", role="lead", stage="plan", inputs={"ticket": {"title": "x"}, "spec": {"criteria": [{}]}}
    )
    m = ctx.factory.spec.models["opus"]
    assert u.cost_usd == pytest.approx((u.tokens_in * m.input + u.tokens_out * m.output) / 1e6, rel=1e-3)
    assert (
        json.loads((ctx.factory.path("runs.nosync") / "FACT-1" / "lead" / "1" / "usage.json").read_text())["model"]
        == "claude-opus-5-5"
    )
