"""FakeHarness: a scripted, deterministic stand-in for a model. No network, no spend. It derives plausible outputs
from the ticket text so the whole pipeline runs end to end, and reports usage priced at the real model rates from
token estimates (about 4 characters per token), so budgets, telemetry and reports behave as they will live.

Tests (and demo seeds) can override any call with a script: {(role, stage): [output_dict, ...]} consumed in order,
or a callable (call) -> output_dict.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from ..config import AgentSpec, ModelSpec
from .base import AgentCall, RawResult, Usage, price

Script = dict[tuple[str, str], list[dict] | Callable[[AgentCall], dict]]


def _tok(text: str) -> int:
    return max(1, len(text) // 4)


def _has(text: str, *words: str) -> bool:
    return any(re.search(rf"\b{re.escape(w)}", text, re.I) for w in words)


class FakeHarness:
    name = "fake"

    def __init__(self, script: Script | None = None):
        self.script = dict(script or {})
        self.calls: list[AgentCall] = []

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        self.calls.append(call)
        scripted = self.script.get((call.role, call.stage))
        if callable(scripted):
            output = scripted(call)
        elif scripted:
            output = scripted.pop(0)
        else:
            output = getattr(self, f"_{call.role}_{call.stage.replace('-', '_')}")(call.inputs)
        prompt_in = json.dumps(call.inputs, default=str)
        out_text = json.dumps(output)
        cached = _tok(system_prompt) if call.attempt > 1 else 0
        usage = Usage(
            model=model.id,
            tokens_in=_tok(system_prompt) + _tok(prompt_in) - cached,
            tokens_out=_tok(out_text) + 60,
            tokens_cached=cached,
            duration_s=round(0.4 + len(out_text) / 4000, 2),
        )
        usage.cost_usd = price(model, usage.tokens_in, usage.tokens_out, usage.tokens_cached)
        transcript = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt_in},
            {"role": "assistant", "content": out_text},
        ]
        return RawResult(output=output, usage=usage, transcript=transcript)

    # ---------------- default behaviour, derived from the ticket ----------------

    @staticmethod
    def _text(inputs: dict) -> str:
        t = inputs.get("ticket", {})
        return f"{t.get('title', '')}\n{t.get('description', '')}"

    def _pm_clarify(self, inputs: dict) -> dict:
        text = self._text(inputs)
        pending = inputs.get("unanswered")  # follow-up round: re-ask only what is still open
        if pending:
            return {"questions": pending, "notes": "follow-up on unanswered questions"}
        qs = []
        if not _has(text, "given", "acceptance", "should show", "expected"):
            qs.append(
                {
                    "text": "What should the user see when this works as intended?",
                    "predicted": "the updated list with the change applied",
                    "confidence": 0.55,
                }
            )
        if _has(text, "filter", "search", "sort"):
            qs.append(
                {
                    "text": "Which fields should be available to filter or sort by?",
                    "predicted": "status and priority",
                    "confidence": 0.6,
                }
            )
        if _has(text, "export", "csv", "download"):
            qs.append(
                {
                    "text": "Which columns should the export include, and in what order?",
                    "predicted": "title, status, priority, due date",
                    "confidence": 0.5,
                }
            )
        if _has(text, "remind", "notify", "email", "notification"):
            qs.append(
                {
                    "text": "Who should receive the notification, and when?",
                    "predicted": "the assignee, the day before the due date",
                    "confidence": 0.5,
                }
            )
        if _has(text, "delete", "remove", "archive"):
            qs.append(
                {
                    "text": "Should removed items be recoverable, and for how long?",
                    "predicted": "no, deletion is permanent",
                    "confidence": 0.4,
                }
            )
        qs.append(
            {
                "text": "Which users should be able to use this?",
                "predicted": "members of the project",
                "confidence": 0.7,
            }
        )
        return {"questions": qs[:4], "notes": ""}

    def _tpm_clarify(self, inputs: dict) -> dict:
        text = self._text(inputs)
        if _has(text, "migrat", "schema", "column", "database"):
            work = "data/migration"
        elif _has(text, "bug", "fix", "error", "broken", "crash", "wrong"):
            work = "bug fix"
        elif _has(text, "refactor", "clean up", "restructure"):
            work = "refactor"
        elif _has(text, "endpoint", "api", "webhook"):
            work = "API change"
        elif _has(text, "button", "page", "screen", "layout", "ui", "style"):
            work = "UI change"
        elif _has(text, "deploy", "ci", "docker", "pipeline"):
            work = "infra"
        else:
            work = "small feature"
        big = _has(text, "rewrite", "entire", "whole app", "all pages", "redesign everything", "new service")
        size = "XL" if big else ("M" if len(text) > 400 or work in ("data/migration", "API change") else "S")
        questions = []
        if work == "data/migration":
            questions.append(
                {
                    "text": "Should existing rows be backfilled, and with which value?",
                    "predicted": "yes, with a sensible default",
                    "confidence": 0.45,
                }
            )
        return {
            "questions": questions,
            "work_type": work,
            "size": size,
            "oversized": size == "XL",
            "reason": "touches most of the app; split it into smaller tickets" if size == "XL" else "",
            "sensitive": _has(text, "auth", "login", "password", "permission", "payment", "delete"),
        }

    def _pm_spec(self, inputs: dict) -> dict:
        t = inputs.get("ticket", {})
        answers = inputs.get("answers", [])
        criteria = [
            {
                "given": "a signed-in project member",
                "when": f"they use: {t.get('title', 'the feature')}",
                "then": "the change works as described in the ticket",
            }
        ]
        for a in answers:
            if a.get("answer"):
                criteria.append(
                    {
                        "given": "the feature is available",
                        "when": f"it comes to: {a['question'].rstrip('?').lower()}",
                        "then": a["answer"],
                    }
                )
        assumptions = [f"{a['question'].rstrip('?')}: {a['predicted']}" for a in inputs.get("unanswered_assumed", [])]
        feedback = inputs.get("feedback")
        if feedback:
            criteria.append({"given": "the creator's feedback", "when": "the spec is revised", "then": feedback[:150]})
        return {
            "summary": t.get("title", "")[:200],
            "criteria": criteria[:6],
            "assumptions": assumptions[:5],
            "out_of_scope": [],
        }

    def _lead_plan(self, inputs: dict) -> dict:
        spec = inputs.get("spec", {})
        n = len(spec.get("criteria", [])) or 1
        text = self._text(inputs)
        subtasks = [
            {
                "id": "S1",
                "title": "Write failing tests for the acceptance criteria",
                "owner": "dev",
                "files": [],
                "criteria": list(range(1, n + 1)),
            },
            {
                "id": "S2",
                "title": "Implement the change following the repo patterns",
                "owner": "dev",
                "files": [],
                "criteria": list(range(1, n + 1)),
            },
            {
                "id": "S3",
                "title": "Verify each criterion and add missing tests",
                "owner": "qa",
                "files": [],
                "criteria": list(range(1, n + 1)),
            },
            {
                "id": "S4",
                "title": "Playwright spec for the main flow, with video",
                "owner": "e2e",
                "files": [],
                "criteria": [1],
            },
        ]
        feedback = inputs.get("feedback")
        if feedback:
            subtasks.append(
                {
                    "id": "S5",
                    "title": f"Address plan feedback: {feedback[:100]}",
                    "owner": "dev",
                    "files": [],
                    "criteria": [],
                }
            )
        return {
            "subtasks": subtasks,
            "size": inputs.get("size") or "S",
            "touches_sensitive": _has(text, "auth", "login", "password", "permission", "payment"),
            "touches_schema": _has(text, "migrat", "schema", "column"),
            "pattern_breaks": [],
            "risks": [],
        }
