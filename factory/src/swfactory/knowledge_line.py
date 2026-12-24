"""How the knowledge part reaches the ticket line: registered with extras.py when this module is imported.

This is the only place where the line and the part meet. It turns a ticket into what swf_records.parts asks for, and
the answers into what the line understands. It never imports a part: `line.knowledge` is whichever one factory.yaml
names, or None."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sqlite3
from pathlib import Path

from swf_base import source
from swf_records import Change
from swf_records.parts import Agreed, Checkout, Subject, Verdict

from . import db, extras, knowledge_part, records
from . import verify as V
from .extras import Check
from .profile import parse_profile

MAP_FOR = {("tpm", "clarify"), ("lead", "plan"), ("lead", "mission-plan")}
DECISIONS_FOR = MAP_FOR | {("pm", "clarify"), ("pm", "spec")}
STATUS = {"warn": "advice", "unavailable": "not checked"}  # a record's check -> extras.Check
PROVIDER = ".factory-provider"  # inside the caller's checkout: a sandbox sees one folder
MAX_CONTRACTS = 4


def tick(line) -> None:
    """The part's upkeep. Whatever goes wrong is recorded, and the tickets go on."""
    p = line.knowledge
    if p is None:
        return
    try:
        p.tick()
        if line.f.spec.subsystems.knowledge == "builtin":
            knowledge_part.hear(line.con, p)
    except Exception as e:  # noqa: BLE001
        with contextlib.suppress(sqlite3.Error):
            db.event(line.con, None, "knowledge_error", line.clock(), error=f"{type(e).__name__}: {e}"[:300])


def context(line, t, role: str, stage: str, inputs: dict) -> dict:
    p, want = line.knowledge, set()
    if (role, stage) in DECISIONS_FOR:
        want.add("decisions")
    if (role, stage) in MAP_FOR:
        want |= {"map", "files"} if role == "lead" else {"map"}
    if p is None or not want:
        return {}
    return p.context(Subject(t.project, t.repo, f"{t.title} {t.description} {t.spec_json or ''}"), want)


def plan_holds(line, t, plan) -> list[str]:
    """What the plan does to earlier decisions and to known callers. Both are for a person, whatever the trust."""
    p = line.knowledge
    if p is None:
        return []
    extra = list(t.flags.get("needs_sensitive") or [])  # files the Dev turned out to need
    if extra and plan.subtasks:
        first = plan.subtasks[0].model_copy(update={"files": [*plan.subtasks[0].files, *extra]})
        plan = plan.model_copy(update={"subtasks": [first, *plan.subtasks[1:]]})
    asked = p.questions(records.draft(t, plan.model_dump()), t.project)
    line.set_flags(t, plan_breaks=asked.told or None)
    return asked.ask


def _change(line, t, ctx) -> Change:
    base = line.ticket(t.key).flags["profile_base"]
    return Change(ticket=t.key, repo=t.repo, branch=f"{t.key}", base_commit=base, files=ctx.changed)


def _agreed(line, t) -> Agreed:
    flags = line.ticket(t.key).flags
    return Agreed(flags.get("plan_breaks") or {}, " ".join(flags.get("plan_holds") or []))


def _as_check(v: Verdict | None) -> Check | None:
    if v is None:
        return None
    c = v.check
    return Check(c.name, STATUS.get(c.status, c.status), c.detail, v.evidence, v.hold, v.data)


def decisions_check(line, t, ctx) -> Check | None:
    p = line.knowledge
    return _as_check(p.designs(_change(line, t, ctx), t.project, _agreed(line, t))) if p else None


def known_callers(line, t, ctx) -> Check | None:
    p = line.knowledge
    if p is None:
        return None
    change = _change(line, t, ctx)
    at = Checkout(ctx.path, change.base_commit)
    return _as_check(p.callers(change, t.project, at, _agreed(line, t), Contracts(line, t, at)))


extras.CONTEXT.append(context)
extras.PLAN_HOLDS.append(plan_holds)
extras.CHECKS += [known_callers, decisions_check]


# ------------------------------------------------------------------------------------------------ contract checks


class Contracts:
    """Runs the `contract` command of a caller's profile, in the caller's own sandbox (swf_records.parts.Contract)."""

    def __init__(self, line, t, at: Checkout):
        self.line, self.t, self.at, self.ran = line, t, at, 0

    def __call__(self, name: str, sha: str, read, tree: str) -> dict:
        line = self.line
        spec = line.f.spec.repos.get(name)
        if spec is None:
            return {}
        try:
            text = read(spec.profile)
            profile = parse_profile(text, sandbox=line.f.spec.runner.kind == "docker") if text else None
        except Exception:  # noqa: BLE001 - its own profile check says what is wrong with it
            return {"result": "not run"}
        if profile is None or not profile.commands.contract:
            return {"result": "no command"}
        if self.ran >= MAX_CONTRACTS:
            return {"result": "not run"}
        self.ran += 1
        try:
            got = _contract(line, self.t, self.at.path, name, spec, sha, profile, self.at.base, tree)
        except Exception as e:  # noqa: BLE001 - docker, network, a broken checkout: said as "could not run"
            got = {"result": "not run", "tail": f"{type(e).__name__}: {e}"[:1000]}
        tail = got.get("tail", "")[-500:]
        db.event(line.con, self.t.key, "contract_check", line.clock(), caller=name, result=got["result"], output=tail)
        return {"cmd": profile.commands.contract, **got}


def _contract(line, t, provider: Path, name: str, spec, sha: str, profile, base: str, tree: str) -> dict:
    timeout = line.f.spec.runner.timeout_s
    key = f"{t.key}-contract-{re.sub(r'[^A-Za-z0-9-]+', '-', name)[:40]}"
    line.workspace.remove(key, spec.url)  # left by a run that was cut short
    line.workspace.fetched_clone(spec.url, spec.default_branch)
    where = line.workspace.detached(spec.url, sha, key)
    try:
        if os.path.lexists(where / PROVIDER):  # never write through something the caller's repo put there
            return {"result": "not run", "tail": f"the repo has a {PROVIDER} of its own"}
        # Both are written before anything runs, so nothing that runs can choose where the host writes.
        source.export(provider, base, where / PROVIDER / "main")
        source.export(provider, tree, where / PROVIDER / "branch")
        line.runner.prepare(key, where)
        for step in V.install(line.runner, key, profile, timeout):
            if not step.result.ok:
                return {"result": "not run", "tail": f"install failed: {step.result.tail(20)}"}

        def run(side: str):
            alive = getattr(line, "alive", None)
            if alive:
                alive()
            here = f'export FACTORY_PROVIDER_DIR="$PWD/{PROVIDER}/{side}"; '
            return line.runner.run(key, here + profile.commands.contract, timeout)

        before = run("main")
        if not before.ok:
            return {"result": "broken before", "tail": before.tail(20)}
        after = run("branch")
        return {"result": "pass" if after.ok else "fail", "tail": after.tail(60)}
    finally:
        line.runner.release(key)
        line.workspace.remove(key, spec.url)
        if where.exists():
            shutil.rmtree(where, ignore_errors=True)
