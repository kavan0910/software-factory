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


SCHEMAS: dict[str, type[Out]] = {c.__name__: c for c in (Questions, TechReview, Spec, Plan)}
