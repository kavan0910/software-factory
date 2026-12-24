"""Between a plan record and the two answers a model gives for it: the spec (what) and the steps (how).

The record is loose, since anyone may write one. The answers have limits, so reading one from a record checks it."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .models import Plan
from .replies import Plan as Steps
from .replies import Spec


def _only(value: Any, kind: Any) -> Any:
    """What `kind` knows of a value, and nothing a newer writer added."""
    if isinstance(value, list):
        return [_only(v, kind) for v in value]
    if isinstance(value, dict) and isinstance(kind, type) and issubclass(kind, BaseModel):
        return {k: _only(value[k], _inside(f.annotation)) for k, f in kind.model_fields.items() if k in value}
    return value


def _inside(kind: Any) -> Any:
    args = getattr(kind, "__args__", ())
    return args[0] if args else kind


def spec_of(plan: Plan) -> Spec:
    return Spec.model_validate(_only(plan.model_dump(mode="json"), Spec))


def steps_of(plan: Plan) -> Steps:
    said = _only(plan.model_dump(mode="json"), Steps)
    if said.get("size") is None:
        said.pop("size", None)  # so that what is wrong is "missing"
    for s in said["subtasks"]:
        s["owner"] = s.get("owner") or "dev"
    return Steps.model_validate(said)


def plan_from(ticket: str, repo: str, title: str, spec: Spec | dict, steps: Steps | dict | None = None, **more) -> Plan:
    """A draft, whatever `more` says: a person approves a plan, and never the plan itself."""
    out = spec.model_dump(mode="json") if isinstance(spec, BaseModel) else dict(spec)
    if steps is not None:
        out |= steps.model_dump(mode="json") if isinstance(steps, BaseModel) else dict(steps)
        out["decisions"] = [{**d, "decision": str(d["decision"])} for d in out.get("decisions", [])]
    return Plan(**{**out, "ticket": ticket, "repo": repo, "title": title, **more, "status": "draft"})
