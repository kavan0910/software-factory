"""How the system map and the decisions reach the ticket line: registered with extras.py when this module is imported.

The line itself knows nothing about either. Nothing here imports the orchestrator, the blueprint or a tracker: `line`
is whatever runs the tickets, and gives a database, a clock, a workspace and a runner."""

from __future__ import annotations

import json
import re

from .. import extras
from ..extras import Check
from . import decisions, impact
from .detect import line_of_text
from .system_map import Scope, tick

__all__ = ["tick"]

MAP_FOR = {("tpm", "clarify"), ("lead", "plan"), ("lead", "mission-plan")}
DECISIONS_FOR = MAP_FOR | {("pm", "clarify"), ("pm", "spec")}
MAX_DECISIONS = 12
_DULL = re.compile(
    r"(?i)\.(png|jpe?g|gif|svg|ico|webp|woff2?|ttf|pdf|mp4|zip|lock|snap|map)$|(^|/)(package-lock\.json|go\.sum)$"
)
_WORD = re.compile(r"[A-Z]?[a-z]{2,}|[A-Z]{2,}|\d+")


def _words(text: str) -> set[str]:
    return {w.lower().rstrip("s") for w in _WORD.findall(text)} - {"the", "and", "for", "that", "with", "add", "should"}


def _fit(items: list[str], chars: int) -> list[str]:
    out = []
    for x in items:
        chars -= len(x) + 4  # its quotes, comma and space
        if chars < 0:
            break
        out.append(x)
    return out


def map_input(scope: Scope, repo: str, about: str, max_chars: int, files: list[str] | None) -> dict | None:
    """What one agent is told of the system: this repo first, the parts nearest the ticket's words first, and never more
    than `max_chars`. The rest is counted, so a short list is not taken for a whole one."""
    here = next((r for r in scope.repos if r.name == repo and r.sha), None)
    if here is None:
        return None
    want = _words(about)
    near = lambda s: (-len(want & _words(s)), s.count("/"), s)  # noqa: E731
    uses = scope.uses()
    called: dict[str, list[str]] = {}
    for u in uses:
        if u["provider"] == repo:
            called.setdefault(u["op"], []).append(u["caller"] if u["caller"] != repo else "this repo")
    routes = []
    for r in sorted(here.routes.values(), key=lambda r: near(r.op)):
        by = ", ".join(sorted(set(called.get(r.op, []))))
        routes.append(line_of_text(f"{r.op} in {r.file}{f', called by {by}' if by else ''}", 300))
    calls = [
        line_of_text(f"{u['op']} of {u['provider']}, from {u['file']}", 300)
        for u in uses
        if u["caller"] == repo and u["provider"] != repo
    ]
    others = [
        {"repo": r.name, "kind": r.about.get("kind", ""), "purpose": line_of_text(r.about.get("purpose"), 200)}
        for r in scope.repos
        if r.name != repo
    ]
    share = max_chars // 6
    a = here.about
    out: dict = {
        "repo": repo,
        "read_at_commit": here.sha[:12],
        "kind": a.get("kind", ""),
        "purpose": line_of_text(a.get("purpose"), 400),
        "owner": a.get("owner", ""),
        "depends_on": scope.depends_on(here)[:20],
        "routes": _fit(routes, share * 2),
        "calls_to_other_repos": _fit(sorted(calls, key=near), share),
        "other_repos": others[:12],
        "not_known": _fit(scope.not_known(), share // 2),
    }
    out = {k: v for k, v in out.items() if v}
    if left := len(routes) - len(out.get("routes", [])):
        out["routes_left_out"] = left
    if files is not None:
        named = [line_of_text(f, 200) for f in sorted(files, key=lambda f: (bool(_DULL.search(f)), *near(f)))]
        out["files"] = _fit(named, max_chars - len(str(out)))
        if left := len(named) - len(out["files"]):
            out["files_left_out"] = left
    return out


def context(line, t, role: str, stage: str, inputs: dict) -> dict:
    out: dict = {}
    if (role, stage) in DECISIONS_FOR:
        mine = decisions.matching(line.con, t.project, t.repo, None, line.clock())
        mine.sort(key=lambda d: not d["temporary"])
        if mine:
            out["decisions"] = [decisions.as_input(d) for d in mine[:MAX_DECISIONS]]
        if len(mine) > MAX_DECISIONS:
            out["decisions_left_out"] = len(mine) - MAX_DECISIONS
    spec = line.f.spec.system_map
    if spec.enabled and (role, stage) in MAP_FOR:
        row = line.con.execute("SELECT files_json FROM map_repos WHERE repo = ?", (t.repo,)).fetchone()
        files = json.loads(row["files_json"]) if row and role == "lead" else None
        about = f"{t.title} {t.description} {t.spec_json or ''}"
        found = map_input(Scope(line.con, t.project, t.repo), t.repo, about, spec.max_chars, files)
        if found:
            out["system_map"] = found
    return out


def plan_holds(line, t, plan) -> list[str]:
    """The decisions this plan touches, and what it breaks on purpose. Both are for a person, whatever the trust."""
    extra = list(t.flags.get("needs_sensitive") or [])  # files the Dev turned out to need
    if extra and plan.subtasks:
        first = plan.subtasks[0].model_copy(update={"files": [*plan.subtasks[0].files, *extra]})
        plan = plan.model_copy(update={"subtasks": [first, *plan.subtasks[1:]]})
    asked = decisions.questions(line.con, t.project, t.repo, plan, line.clock())
    said, told = impact.declared_breaks(line, t, plan)
    line.set_flags(t, plan_breaks=told or None)
    return [*asked, *said]


def decisions_check(line, t, ctx) -> Check | None:
    """The Dev may have changed files the plan did not name, and so a temporary design nobody was asked about."""
    asked = " ".join(line.ticket(t.key).flags.get("plan_holds") or [])
    found = decisions.matching(line.con, t.project, t.repo, ctx.changed, line.clock()) if ctx.changed else []
    missed = [d for d in found if d["temporary"] and decisions.label(d) not in asked]
    if not missed:
        return None
    hold = " ".join(
        f"The change touches files under {decisions.label(d)}, which is temporary, and the approved plan did not ask"
        f" about it. The goal: {d['target'].rstrip('.')}. Keep this change, or refactor to the goal first?"
        for d in missed
    )
    return Check("project decisions", "advice", "a person has to decide about a temporary design", hold=hold)


def known_callers(line, t, ctx) -> Check | None:
    return impact.check(line, t, ctx)


extras.CONTEXT.append(context)
extras.PLAN_HOLDS.append(plan_holds)
extras.CHECKS += [known_callers, decisions_check]
