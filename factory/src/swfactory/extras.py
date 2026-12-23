"""Seams for the subsystems around the ticket line (knowledge, system map, flags, design). The line knows only these
three lists; each subsystem adds a function to them from its own module, so one can be taken out and the line still runs.

* CONTEXT: more inputs for an agent call (`system_map`, `decisions`, ...). An extra: one that fails is recorded as a
  `context_error` event and the agent goes without it.
* PLAN_HOLDS: reasons a person must read this plan. A safety rule, so it fails closed: a check that breaks is itself a
  reason. Holds beat every automatic approval (earned trust, the veto window, missions, chores and hot-fixes).
* CHECKS: more checks during verify. A check says what it found; one that breaks is reported as "not checked", never as
  a pass.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from . import db

if TYPE_CHECKING:
    from .profile import RepoProfile
    from .schemas import Plan


@dataclass
class Check:
    """One extra check's outcome. `evidence` goes back to the Dev and stops the change; `hold` is for what the Dev
    can't fix: a person decides, and the text says what. `line` is what the pull request says: it may be public, so it
    names nothing the ticket's own project can't see."""

    name: str
    status: Literal["pass", "fail", "advice", "not checked"]
    line: str
    evidence: list[dict] = field(default_factory=list)
    hold: str = ""
    data: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {"name": self.name, "status": self.status, "line": self.line, "hold": self.hold, "data": self.data}


@dataclass
class VerifyContext:
    path: Path  # the ticket's worktree: written by the sandbox, so never read a rule or a command from it
    profile: RepoProfile  # as the base commit has it
    changed: list[str]
    diff: str
    loop: int


Context = Callable[[object, object, str, str, dict], dict]  # (line, ticket, role, stage, inputs) -> more inputs
PlanHold = Callable[[object, object, "Plan"], list[str]]  # (line, ticket, plan) -> reasons for a person to look
VerifyCheck = Callable[[object, object, VerifyContext], "Check | None"]  # None: nothing to do for this repo

CONTEXT: list[Context] = []
PLAN_HOLDS: list[PlanHold] = []
CHECKS: list[VerifyCheck] = []


def _record(line, key: str, kind: str, fn: Callable, e: Exception) -> None:
    with contextlib.suppress(sqlite3.Error):
        db.event(line.con, key, kind, line.clock(), source=fn.__name__, error=f"{type(e).__name__}: {e}"[:500])


def context(line, t, role: str, stage: str, inputs: dict) -> dict:
    out = dict(inputs)
    for fn in CONTEXT:
        try:
            out |= fn(line, t, role, stage, inputs) or {}
        except Exception as e:  # noqa: BLE001 - background only: the agent works without it, and the event says so
            _record(line, t.key, "context_error", fn, e)
    return out


def plan_holds(line, t, plan: Plan) -> list[str]:
    out: list[str] = []
    for fn in PLAN_HOLDS:
        try:
            out += fn(line, t, plan)
        except Exception as e:  # noqa: BLE001 - fails closed: nobody knows, so a person looks
            _record(line, t.key, "plan_hold_error", fn, e)
            out.append("a check on this plan could not run, so please read it")
    return list(dict.fromkeys(out))


def checks(line, t, ctx: VerifyContext) -> list[Check]:
    out = []
    for fn in CHECKS:
        try:
            c = fn(line, t, ctx)
        except Exception as e:  # noqa: BLE001 - reported as not checked, with the reason in the event
            _record(line, t.key, "check_error", fn, e)
            c = Check(fn.__name__.replace("_", " "), "not checked", "it could not run")
        if c is not None:
            out.append(c)
    return out
