"""Which planning part this factory uses, and the plans that people bring themselves.

`subsystems.planning` in factory.yaml: `builtin` (packages/planning), `off`, or `package.module:function` for another
one that does what swf_records.parts.Planning says. It keeps no database: a ticket's spec and plan are the line's.

The part only proposes. The line seals and posts the questions, decides how many to ask, marks sensitive files, and
waits for the approvals, so none of these depends on who planned.

`factory plan KEY plan.json` puts in a plan that somebody, or their own agent, wrote. It goes through the same
approvals. With the part `off` this is the only way, and a ticket with no plan waits for a person."""

from __future__ import annotations

from pydantic import ValidationError
from swf_records import Plan, dump, load
from swf_records.parts import Planning, Unclear
from swf_records.plans import plan_from, spec_of, steps_of

from . import brevity, db, parts

BEFORE_SPEC = ("intake", "clarify", "awaiting-creator", "spec", "awaiting-approval")
SPEC_AGREED = ("plan", "awaiting-plan-approval")


class PlanRefused(ValueError):
    """This plan can't be used for this ticket; the message says why, for whoever wrote it."""


class Given:
    """A plan that was brought: nothing to ask, and nothing to write."""

    def __init__(self, plan: Plan):
        self.given = plan

    def clarify(self, ask, work, round, unanswered, repos) -> Unclear:
        return Unclear()

    def spec(self, ask, work, answers, assumed, feedback, previous) -> Plan:
        return self.given

    def plan(self, ask, work, agreed, sensitive, feedback, previous) -> Plan:
        return self.given


def part(f) -> Planning | None:
    return parts.get("planning", f, Planning)


def for_ticket(line, t, feedback: str = "") -> Planning | None:
    """Who plans this ticket now. A plan that was brought answers no feedback: then the part revises it, and without a
    part its author has to."""
    given = t.flags.get("given_plan")
    if given and not feedback:
        return Given(load(given, "plan"))
    return line.planning


def give(line, key: str, plan: Plan, by: str) -> str:
    """Use this plan for the ticket. Returns the state the ticket is in then."""
    with line.lease(wait_s=60) as holder:
        if holder:
            raise PlanRefused(f"the runner ({holder}) is working on the line; try again in a moment")
        return _give(line, line.ticket(key), plan, by)


def _give(line, t, plan: Plan, by: str) -> str:
    try:
        spec, steps = spec_of(plan), steps_of(plan)
    except ValidationError as e:
        why = "; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors()[:5])
        raise PlanRefused(f"the plan can't be used: {why}") from None
    if plan.repo != t.repo:
        raise PlanRefused(f"the plan is for {plan.repo}, and {t.key} is about {t.repo}")
    if brevity.fit_spec(spec)[1]:
        raise PlanRefused(f"what it says to build is over {brevity.MAX_SPEC_LINES} lines: make it a smaller change")
    at = t.flags.get("blocked_from") if t.state in ("blocked", "escalated") else t.state
    if at not in BEFORE_SPEC + SPEC_AGREED:
        raise PlanRefused(f"{t.key} is at {t.state}: a plan can be given until the work starts")
    same = bool(t.spec_json) and spec.model_dump_json() == t.spec_json
    if t.state != "escalated" and at in SPEC_AGREED and not same:
        raise PlanRefused("the criteria were approved, so only the steps may change now")
    now = line.clock()
    # Who approved it is not for the plan to say: it is stored as the draft it is.
    kept = plan_from(t.key, t.repo, t.title, spec, steps)
    line.set_flags(t, given_plan=dump(kept), given_by=by, spec_feedback=None, plan_feedback=None)
    line.con.execute("UPDATE tickets SET size = ? WHERE key = ?", (steps.size, t.key))
    db.event(line.con, t.key, "plan_given", now, by=by, steps=len(steps.subtasks))
    move = lambda to, when: line.transition(line.ticket(t.key), to, when, why=f"plan given by {by}")  # noqa: E731
    if t.state == "blocked":
        move(at, "creator_replied")
    if t.state == "escalated":
        move(*(("plan", "operator_resumed_here") if at == "plan" and same else ("clarify", "operator_resumed")))
    elif at == "awaiting-creator":
        move("clarify", "answered_need_more")
    elif at == "awaiting-approval":
        move("spec", "feedback")
    elif at == "awaiting-plan-approval":
        move("plan", "plan_feedback")
    return line.ticket(t.key).state


def needed(line, t, feedback: str = "") -> None:
    """Nobody here writes plans: say so on the ticket, and wait for a person."""
    n = line.con.execute("SELECT MAX(id) FROM transitions WHERE ticket = ?", (t.key,)).fetchone()[0]
    asked = f" What was asked for: {feedback[:500]}" if feedback else ""
    line.post(
        t,
        f"plan-needed:{n}",
        "This factory does not write plans. An operator can give one with `factory plan`; it is then approved here "
        f"like any other.{asked}",
        mention=False,
    )
    line.transition(line.ticket(t.key), "escalated", why="a plan is needed: factory plan KEY plan.json")
