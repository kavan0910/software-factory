"""Typed handoff files between agents (pydantic). Agents exchange these, never chat history; each agent starts with
fresh context, so its cost is bounded. The schema name is what agents/*.yaml lists under `outputs`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Question(Out):
    text: str = Field(min_length=5, max_length=300)
    predicted: str = Field(min_length=1, description="Sealed: never posted to the tracker.")
    confidence: float = Field(ge=0, le=1)
    options: list[str] = []
    design_changing: bool = True


class Questions(Out):
    """PM, clarify stage."""

    questions: list[Question] = Field(default=[], max_length=5)
    notes: str = ""


WorkType = Literal["bug fix", "small feature", "UI change", "API change", "data/migration", "refactor", "infra"]


class TechReview(Out):
    """TPM, clarify stage."""

    questions: list[Question] = Field(default=[], max_length=2)
    work_type: WorkType
    size: Literal["S", "M", "L", "XL"]
    oversized: bool = False
    reason: str = ""
    sensitive: bool = False


class Criterion(Out):
    given: str
    when: str
    then: str


class Spec(Out):
    """PM, spec stage. At most 15 lines when rendered (enforced by brevity)."""

    summary: str = Field(max_length=300)
    criteria: list[Criterion] = Field(min_length=1, max_length=8)
    assumptions: list[str] = Field(default=[], max_length=5)
    out_of_scope: list[str] = Field(default=[], max_length=3)


Owner = Literal["dev", "qa", "e2e", "perf", "security"]


class Subtask(Out):
    id: str
    title: str = Field(max_length=160)
    owner: Owner
    files: list[str] = []
    criteria: list[int] = Field(default=[], description="1-based indexes into spec.criteria")


class PatternBreak(Out):
    pattern: str
    justification: str
    expected_gain: str
    measured_by: str


class Plan(Out):
    """Lead, plan stage (plan.json)."""

    subtasks: list[Subtask] = Field(min_length=1, max_length=12)
    size: Literal["S", "M", "L", "XL"]
    touches_sensitive: bool = False
    touches_schema: bool = False
    pattern_breaks: list[PatternBreak] = []
    risks: list[str] = Field(default=[], max_length=5)


class Edit(Out):
    """One file edit. `replace` swaps one exact, unique occurrence of `find` for `content` (like a str_replace tool)."""

    path: str = Field(min_length=1)
    action: Literal["write", "replace", "append", "delete"]
    content: str | None = None
    find: str | None = None


class Change(Out):
    """Dev (implement) and E2E (verify): a set of edits applied by the orchestrator in the ticket's worktree."""

    edits: list[Edit] = Field(default=[], max_length=40)
    tests_added: list[str] = []
    summary: str = Field(default="", max_length=600)
    self_review: str = Field(default="", max_length=600, description="What the Dev checked in its own diff.")


class CriterionResult(Out):
    index: int = Field(ge=1, description="1-based index into spec.criteria")
    status: Literal["pass", "fail", "untested"]
    evidence: str = Field(default="", max_length=400)


class QAReport(Out):
    """QA (verify): results per acceptance criterion, from the suite results it is given."""

    criteria: list[CriterionResult]
    missing_tests: list[str] = Field(default=[], max_length=5)


class Finding(Out):
    severity: Literal["critical", "high", "medium", "low"]
    file: str = ""
    issue: str = Field(max_length=300)
    fix: str = Field(default="", max_length=300)


class SecurityReport(Out):
    """Security (verify): review of the diff."""

    verdict: Literal["pass", "fail"]
    findings: list[Finding] = Field(default=[], max_length=10)


class ReportSummary(Out):
    """Lead (report): the prose parts of the only final report; the tables are built from the run store."""

    summary: list[str] = Field(min_length=1, max_length=3, description="3 lines for the tracker comment")
    risks: list[str] = Field(default=[], max_length=5)


SCHEMAS: dict[str, type[Out]] = {
    c.__name__: c for c in (Questions, TechReview, Spec, Plan, Change, QAReport, SecurityReport, ReportSummary)
}
