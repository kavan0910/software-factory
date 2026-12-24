"""Our planning part (swf_records.parts.Planning): three people's work, asked for in the right order. It keeps nothing,
so what it is told is all it knows."""

from __future__ import annotations

from swf_records import Plan
from swf_records.parts import Ask, Request, Unclear
from swf_records.plans import plan_from, spec_of, steps_of

from .words import new_questions


def _said(ticket: dict) -> dict:
    return {"ticket": ticket["key"], "repo": ticket.get("repo") or "", "title": ticket.get("title") or ""}


class Planner:
    def clarify(self, ask: Ask, work: Request, round: int, unanswered: list[dict], repos: list[str]) -> Unclear:
        inputs = {"ticket": work.ticket, "round": round, "lessons": work.lessons}
        if unanswered:
            inputs["unanswered"] = unanswered
        pm = ask("pm", "clarify", inputs)
        if round > 1:
            return Unclear(list(pm.questions))
        inputs = {"ticket": work.ticket, "pm_questions": [q.text for q in pm.questions]}
        if repos:
            inputs["repos"] = repos
        tpm = ask("tpm", "clarify", inputs)
        # The TPM must not ask again what the PM asks.
        return Unclear(list(pm.questions), new_questions(pm.questions, tpm.questions), tpm)

    def spec(
        self, ask: Ask, work: Request, answers: list[dict], assumed: list[dict], feedback: str, previous: Plan | None
    ) -> Plan:
        inputs = {"ticket": work.ticket, "answers": answers, "unanswered_assumed": assumed, "lessons": work.lessons}
        if feedback:
            inputs["feedback"] = feedback
            inputs["previous_spec"] = spec_of(previous).model_dump(mode="json") if previous else None
        return plan_from(**_said(work.ticket), spec=ask("pm", "spec", inputs))

    def plan(
        self, ask: Ask, work: Request, agreed: Plan, sensitive: list[str], feedback: str, previous: Plan | None
    ) -> Plan:
        spec = spec_of(agreed).model_dump(mode="json")
        inputs = {"ticket": work.ticket, "spec": spec, "size": agreed.size, "lessons": work.lessons}
        if sensitive:
            inputs["sensitive_paths"] = sensitive
        if feedback:
            inputs["feedback"] = feedback
            inputs["previous_plan"] = steps_of(previous).model_dump(mode="json") if previous else None
        return plan_from(**_said(work.ticket), spec=spec, steps=ask("lead", "plan", inputs))
