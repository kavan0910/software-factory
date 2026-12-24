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


# ------------------------------------------------------------------------------------------------ planning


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
    spans_repos: bool = Field(
        default=False,
        description="True when the change needs more than one of the project's repos (only when `repos` is given).",
    )
    sensitive: bool = False
    modules: list[str] = Field(default=[], max_length=8, description="Repo paths the ticket will likely touch.")
    migration_note: str = Field(
        default="",
        max_length=600,
        description="Data/migration work only: rollout order, backfill and how to roll the migration back.",
    )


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
    abuse_cases: list[str] = Field(
        default=[], max_length=3, description="What the change must refuse, when someone could misuse it. Often empty."
    )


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


class DecisionAnswer(Out):
    """What the plan does about one of the project's `decisions` it touches."""

    decision: int = Field(description="The decision's id")
    answer: Literal["follow", "move"] = Field(
        description="follow: build on the design as it is. move: change it to the decision's goal in this ticket."
    )
    why: str = Field(default="", max_length=600)


class ApiBreak(Out):
    """A route this change removes or narrows on purpose, although something may call it. A person approves it."""

    route: str = Field(max_length=300, description="METHOD /full/path, as `system_map` lists it")
    why: str = Field(max_length=600)


class Plan(Out):
    """Lead, plan stage (plan.json)."""

    subtasks: list[Subtask] = Field(min_length=1, max_length=12)
    size: Literal["S", "M", "L", "XL"]
    touches_sensitive: bool = False
    touches_schema: bool = False
    pattern_breaks: list[PatternBreak] = []
    flag: str = Field(default="", max_length=60, description="The feature flag this ships behind, if any.")
    risks: list[str] = Field(default=[], max_length=5)
    decisions: list[DecisionAnswer] = Field(default=[], max_length=20, description="One per decision the plan touches")
    breaks: list[ApiBreak] = Field(default=[], max_length=20, description="Intended breaking changes; usually none")


# ------------------------------------------------------------------------------------------------ execution


class Change(Out):
    """Dev (implement) and E2E (verify): a set of edits applied by whoever asked, after its own rules."""

    edits: list[Edit] = Field(default=[], max_length=40)
    tests_added: list[str] = []
    summary: str = Field(default="", max_length=600)
    self_review: str = Field(default="", max_length=600, description="What the Dev checked in its own diff.")
