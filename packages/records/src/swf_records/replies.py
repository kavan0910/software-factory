"""What a model has to answer, for the agents that belong to a part. The part checks the answer against these, and a
factory that runs the agents does too, so they are here and not in either."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Edit(Out):
    """One file edit. `replace` swaps one exact, unique occurrence of `find` for `content` (like a str_replace tool)."""

    path: str = Field(min_length=1)
    action: Literal["write", "replace", "append", "delete"]
    content: str | None = None
    find: str | None = None


class Hypothesis(Out):
    op: str = Field(description="METHOD /path")
    kind: Literal["idor", "authn", "injection", "other"]
    rationale: str = Field(max_length=300)


class ReconReport(Out):
    """Red team recon: the attack surface as testable hypotheses, most likely first."""

    hypotheses: list[Hypothesis] = Field(default=[], max_length=40)
    summary: str = Field(default="", max_length=600)


class ExploitPlan(Out):
    """Red team exploit: which operations to probe (METHOD /path), inside the rules of engagement."""

    probe_ops: list[str] = Field(default=[], max_length=40)
    notes: str = Field(default="", max_length=600)


class TriageReport(Out):
    """Red team triage: a confirmed kill chain as an actionable bug."""

    severity: Literal["critical", "high", "medium", "low"]
    title: str = Field(min_length=10, max_length=160)
    impact: str = Field(max_length=600)
    cwe: str = Field(default="", max_length=20)
    fix: str = Field(max_length=600)


def _clip(n: int):
    """An explanation that runs long is cut, not refused: refusing the reply would lose the finding it is about."""
    return BeforeValidator(lambda v: v[: n - 1] + "…" if isinstance(v, str) and len(v) > n else v)


class SourceFinding(Out):
    severity: Literal["critical", "high", "medium", "low"]
    cwe: str = Field(pattern=r"^CWE-\d{1,5}$")
    title: str = Field(min_length=10, max_length=160)
    quote: str = Field(min_length=8, max_length=600, description="The lines at fault, copied exactly from the file")
    why: Annotated[str, _clip(600)] = Field(max_length=600)
    fix: Annotated[str, _clip(600)] = Field(default="", max_length=600)


class SourceReport(Out):
    """Source review: one part of a repo's code."""

    findings: list[SourceFinding] = Field(default=[], max_length=10)


class SourceDefence(Out):
    """Source review: one side's case, that a reported flaw is real or that it is not."""

    case: Annotated[str, _clip(2500)] = Field(min_length=5, max_length=2500)


class SourceVerdict(Out):
    """Source review: the decision on one reported flaw."""

    verdict: Literal["confirmed", "rejected", "unsure"]
    reason: Annotated[str, _clip(600)] = Field(min_length=5, max_length=600)


class SecurityAnswer(Out):
    """Security Assistant: a short answer from what the Security Lab already knows."""

    answer: str = Field(min_length=2, max_length=1500)
    suggest_scan: bool = False
