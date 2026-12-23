"""run_agent: the single entry point for every agent call. It builds the role's system prompt (role prompt + skills),
enforces the per-ticket budget before and after the call, validates the output against the stage's schema (one
retry on a schema error), records everything under runs/<ticket>/<agent>/<attempt>/ and writes a row to `runs`.

    out, usage = run_agent(ctx, ticket="FACT-1", role="pm", stage="clarify", inputs={...})
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .. import credentials, db, guardrails
from ..config import Factory
from ..retention import redact
from ..schemas import SCHEMAS
from .base import AgentCall, AgentOutputInvalid, DailyBudgetExceeded, Harness, OverBudget, RealCallsDisabled, Usage
from .fake import FakeHarness
from .real import ClaudeCliHarness, GeminiHarness, SdkHarness

__all__ = [
    "AgentOutputInvalid",
    "DailyBudgetExceeded",
    "HarnessContext",
    "OverBudget",
    "RealCallsDisabled",
    "make_harness",
    "run_agent",
]


@dataclass
class HarnessContext:
    factory: Factory
    con: sqlite3.Connection
    harness: Harness
    clock: object = time.time


class ByoHarness:
    """The default harness, unless the person running the factory switched on "Use my own API key" in Settings.

    Decided at every call, not at start-up, so flipping the switch takes effect on the next agent call without a
    restart and in every process that shares the state database (the runner, the console, the CLI). On, the call goes to
    the chosen provider on the person's own key; off, it goes wherever factory.yaml says (the scripted model, by
    default). The budget caps apply either way."""

    def __init__(self, factory: Factory, base: Harness):
        self.factory, self.base, self._last = factory, base, base

    @property
    def name(self) -> str:  # recorded on the run row, so it is the harness the last call actually used
        return self._last.name

    def run(self, call, agent, model, system_prompt):
        f = self.factory
        con = db.connect(f.path(f.spec.paths.state_db))
        try:
            provider = credentials.provider_enabled(con)
        finally:
            con.close()
        if provider is None:
            self._last = self.base
            return self.base.run(call, agent, model, system_prompt)
        key = credentials.read_key(provider)
        if not key:
            raise RealCallsDisabled(
                f"Settings says to use your own {credentials.PROVIDERS[provider].name} key, "
                "but none is stored: add it again"
            )
        self._last = _build(f, credentials.PROVIDERS[provider].harness, allow=True, key=key)
        return self._last.run(call, agent, model, system_prompt)


def make_harness(factory: Factory, kind: str | None = None) -> Harness:
    """`kind` given: exactly that harness (benchmarks and tests ask for one). Not given: the factory's default, which a
    person's own API key (Settings) can override at call time."""
    if kind:
        return _build(factory, kind)
    return ByoHarness(factory, _build(factory, factory.spec.harness.default))


def _build(factory: Factory, kind: str, *, allow: bool | None = None, key: str | None = None) -> Harness:
    allow = factory.spec.harness.allow_real_calls if allow is None else allow
    if kind == "fake":
        scripts = factory.spec.harness.fake_scripts
        return FakeHarness(scripts_dir=factory.path(scripts) if scripts else None)
    if kind == "sdk":
        return SdkHarness(allow, max_call_usd=factory.spec.harness.max_call_usd, key=key)
    if kind == "claude-cli":
        return ClaudeCliHarness(allow, max_call_usd=factory.spec.harness.max_call_usd)
    if kind == "gemini":  # keyed by the tier's Claude model id, which is what run_agent passes in
        tiers = factory.spec.models
        return GeminiHarness(
            allow,
            {tiers[t].id: m for t, m in factory.spec.harness.gemini.items() if t in tiers},
            max_output_tokens=factory.spec.harness.max_output_tokens,
            key=key,
        )
    raise ValueError(f"unknown harness {kind!r}")


def system_prompt(factory: Factory, role: str) -> str:
    agent = factory.agents[role]
    parts = [agent.prompt.strip()]
    for s in agent.skills:  # skills are small and cacheable; tools are loaded on demand, never all schemas
        parts.append((factory.root / factory.spec.skills_dir / s / "SKILL.md").read_text().strip())
    return "\n\n---\n\n".join(parts)


def _next_attempt(con: sqlite3.Connection, ticket: str, role: str) -> int:
    row = con.execute("SELECT COALESCE(MAX(attempt), 0) FROM runs WHERE ticket = ? AND agent = ?", (ticket, role))
    return row.fetchone()[0] + 1


DECLINED = ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION")  # finish reasons that are a refusal


def run_agent(
    ctx: HarnessContext,
    *,
    ticket: str,
    role: str,
    stage: str,
    inputs: dict,
    budgeted: bool = True,
    pictures: list | None = None,
) -> tuple[BaseModel, Usage]:
    """budgeted=False is for the offline agents (scorer, improver): their spend is recorded in the same run store but
    tracked on its own, and never stops a ticket."""
    f = ctx.factory
    agent = f.agents[role]
    schema_name = agent.outputs.get(stage)
    if not schema_name or schema_name not in SCHEMAS:
        raise ValueError(f"agent {role!r} declares no output schema for stage {stage!r}")
    schema = SCHEMAS[schema_name]
    hard = f.spec.budget_usd["hard"]
    row = ctx.con.execute("SELECT flags_json FROM tickets WHERE key = ?", (ticket,)).fetchone()
    if row and row["flags_json"]:  # a lane's own budget (an incident's hot-fix gets less than a feature)
        hard = float(json.loads(row["flags_json"]).get("budget_hard") or hard)
    spent = db.spent_usd(ctx.con, ticket)
    if budgeted and spent >= hard:
        raise OverBudget(ticket, spent, hard)
    check_daily(ctx)

    # Input guardrail: personal data never reaches the model, the run record or the transcript. One choke point for
    # every agent and stage, so a new agent or input is covered without anyone remembering to mask it.
    inputs, masked = guardrails.mask_inputs(inputs, f.spec.guardrails)
    if masked.total:
        db.event(ctx.con, ticket, "pii_masked", ctx.clock(), agent=role, stage=stage, **masked.counts)

    model = f.model_for(role)
    prompt = system_prompt(f, role)
    last_error = None
    for _ in range(2):  # one retry on a schema error
        attempt = _next_attempt(ctx.con, ticket, role)
        call = AgentCall(ticket, role, stage, attempt, inputs, schema, pictures or [])
        run_dir = f.path(f.spec.paths.runs) / ticket / role / str(attempt)
        run_dir.mkdir(parents=True, exist_ok=True)
        started = ctx.clock()
        (run_dir / "input.json").write_text(redact(json.dumps(inputs, indent=2, default=str)))
        (run_dir / "system_prompt.md").write_text(redact(prompt))
        raw = ctx.harness.run(call, agent, model, prompt)
        _write_transcript(run_dir, raw.transcript)
        (run_dir / "usage.json").write_text(json.dumps(asdict(raw.usage), indent=2))
        try:
            out = schema.model_validate(raw.output)
            status = "ok"
            (run_dir / "output.json").write_text(redact(out.model_dump_json(indent=2)))
        except ValidationError as e:
            out, status, last_error = None, "invalid-output", e
            (run_dir / "output.invalid.json").write_text(redact(json.dumps(raw.output, indent=2, default=str)))
            (run_dir / "error.txt").write_text(str(e))
        _record(ctx.con, ticket, role, stage, attempt, ctx.harness.name, raw.usage, status, run_dir, started)
        db.event(
            ctx.con,
            ticket,
            "agent_run",
            ctx.clock(),
            agent=role,
            stage=stage,
            attempt=attempt,
            status=status,
            cost=raw.usage.cost_usd,
        )
        spent = db.spent_usd(ctx.con, ticket)
        soft = f.spec.budget_usd["soft"]
        if budgeted and spent >= soft and spent - raw.usage.cost_usd < soft:
            db.event(ctx.con, ticket, "budget_soft", ctx.clock(), spent=round(spent, 4), soft=soft)
        if out is not None:
            if budgeted and spent >= hard:
                raise OverBudget(ticket, spent, hard)
            return out, raw.usage
        if budgeted and spent >= hard:
            raise OverBudget(ticket, spent, hard)
        if isinstance(raw.output, dict) and raw.output.get("_finish") in DECLINED:
            # The provider's own filter said no. Asking again is paid for and gets the same answer.
            raise AgentOutputInvalid(f"{role}/{stage}: the model declined to answer ({raw.output['_finish']})")
        if isinstance(raw.output, dict) and raw.output.get("_finish") == "MAX_TOKENS":
            # The same call would be cut off again: don't pay for a second one.
            raise AgentOutputInvalid(
                f"{role}/{stage} was cut off at the output limit; raise harness.max_output_tokens in factory.yaml"
            )
    raise AgentOutputInvalid(f"{role}/{stage} returned output that does not match {schema_name}: {last_error}")


def check_daily(ctx: HarnessContext) -> None:
    """One spend ledger over every agent call (COST-1): the per-ticket budget can't see offline agents or the sum of
    many tickets. At the cap the line is paused with the reason recorded, so it does not retry on every tick."""
    override = db.get_control(ctx.con, "budget_daily")  # `factory budget --daily N`: no restart needed
    daily = float(override) if override else ctx.factory.spec.budget_usd.get("daily")
    if not daily:
        return
    now = ctx.clock()
    spent = ctx.con.execute(
        "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE started_at >= ?", (now - 86400,)
    ).fetchone()[0]
    if spent >= daily:
        if db.get_control(ctx.con, "paused") != "1":
            db.set_control(ctx.con, "paused", "1")
            db.event(ctx.con, None, "daily_budget_paused", now, spent=round(spent, 4), daily=daily)
        raise DailyBudgetExceeded(spent, daily)


def _write_transcript(run_dir: Path, transcript: list[dict]) -> None:
    with (run_dir / "transcript.jsonl").open("w") as fh:
        for item in transcript:
            fh.write(redact(json.dumps(item, default=str)) + "\n")


def _record(con, ticket, role, stage, attempt, harness, u: Usage, status, run_dir: Path, started) -> None:
    con.execute(
        "INSERT INTO runs (ticket, agent, stage, attempt, harness, model, tokens_in, tokens_out, tokens_cached,"
        " cost_usd, duration_s, status, path, started_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ticket,
            role,
            stage,
            attempt,
            harness,
            u.model,
            u.tokens_in,
            u.tokens_out,
            u.tokens_cached,
            u.cost_usd,
            u.duration_s,
            status,
            str(run_dir),
            started,
        ),
    )
