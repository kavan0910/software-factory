"""Typed handoff files between agents (pydantic). Agents exchange these, never chat history; each agent starts with
fresh context, so its cost is bounded. The schema name is what agents/*.yaml lists under `outputs`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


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


class Judgement(Out):
    """Scorer (score): a judge's grade of one condensed run against one scorer's rubric."""

    score: float = Field(ge=0, le=1)
    reason: str = Field(max_length=400)
    evidence: list[str] = Field(default=[], max_length=5)


class LessonDraft(Out):
    text: str = Field(min_length=10, max_length=240)
    kind: Literal["clarify", "spec", "plan", "implement", "verify", "review"]
    scope: Literal["creator", "repo", "global"] = "repo"
    question: str = ""  # for answer lessons: the question the creator answered
    answer: str = ""


class Retro(Out):
    """Lead (retro): candidate lessons from one finished ticket, and which served lessons actually helped."""

    lessons: list[LessonDraft] = Field(default=[], max_length=5)
    helped: list[int] = Field(default=[], description="ids of served lessons that shaped a good decision")


class Improvement(Out):
    """Improver (improve): one change to the factory definition, with the evidence behind it."""

    title: str = Field(min_length=5, max_length=100)
    rationale: str = Field(max_length=800)
    expected_effect: str = Field(max_length=300)
    edits: list[Edit] = Field(min_length=1, max_length=10)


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


class SealedScenario(Out):
    """One hidden acceptance scenario: a test file QA writes from one spec criterion. The Dev never sees it."""

    criterion: int = Field(ge=1, description="1-based index into spec.criteria")
    name: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}$", description="File name, e.g. test_sealed_1.py")
    content: str = Field(min_length=1, max_length=8000)


class SetupCheck(Out):
    """A test file that proves the scenarios' setup works on the code as it is today, before anything is built."""

    name: str = Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}$", description="File name, e.g. test_sealed_setup.py")
    content: str = Field(min_length=1, max_length=8000)


class SealedScenarios(Out):
    """QA, seal stage: acceptance scenarios written from the approved spec before the Dev starts (R6.4)."""

    scenarios: list[SealedScenario] = Field(default=[], max_length=8)
    setup_check: SetupCheck | None = Field(
        default=None,
        description="Required with any scenario: every setup step the scenarios take (reach the app, sign in, call the "
        "existing routes that create their data), each asserted, and nothing the spec adds. It must pass today.",
    )


ID = r"^[A-Za-z][A-Za-z0-9_-]{0,15}$"


class MissionChild(Out):
    id: str = Field(pattern=ID, description="e.g. C1")
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=800)
    depends_on: list[str] = Field(default=[], max_length=7)
    milestone: str = Field(pattern=ID)
    interface: str = Field(
        default="", max_length=300, description="The public names this child adds, e.g. calc.mul(a, b) -> number."
    )
    repo: str = Field(
        default="",
        max_length=60,
        description="The project repo this child changes (one of `repos`); empty means the project's first repo.",
    )


class Milestone(Out):
    id: str = Field(pattern=ID, description="e.g. M1")
    title: str = Field(min_length=3, max_length=120)
    goal: str = Field(max_length=400, description="What is true end to end, on main, when this milestone closes.")


class MissionPlan(Out):
    """Lead, mission-plan stage: an oversized ticket as child tickets with dependencies and ordered milestones."""

    summary: str = Field(default="", max_length=400)
    oversized: bool = Field(False, description="True when even a mission can't split it into reviewable tickets.")
    reason: str = Field(default="", max_length=300)
    milestones: list[Milestone] = Field(default=[], max_length=4)
    children: list[MissionChild] = Field(default=[], max_length=8)


class CharterTicket(Out):
    objective: str = Field(pattern=ID + "|^[a-z0-9-]{1,40}$")
    signal: str = Field(default="", max_length=80, description="The evidence this fixes, e.g. a Sentry issue id.")
    title: str = Field(min_length=5, max_length=120)
    description: str = Field(max_length=1500)


class CharterActions(Out):
    """Charter Manager, charter stage: tickets to file (it never edits code) and a wiki entry."""

    tickets: list[CharterTicket] = Field(default=[], max_length=3)
    wiki: str = Field(default="", max_length=1200, description="What changed since the last heartbeat and why.")


class Postmortem(Out):
    """Lead, postmortem stage: written when an incident's hot-fix is released (blameless)."""

    summary: str = Field(max_length=400)
    impact: str = Field(max_length=400)
    root_cause: str = Field(max_length=600)
    what_went_well: list[str] = Field(default=[], max_length=5)
    what_went_wrong: list[str] = Field(default=[], max_length=5)
    actions: list[str] = Field(default=[], max_length=5)


SCHEMAS: dict[str, type[Out]] = {
    c.__name__: c
    for c in (
        Questions,
        TechReview,
        Spec,
        Plan,
        Change,
        QAReport,
        SecurityReport,
        ReportSummary,
        Judgement,
        Retro,
        Improvement,
        ReconReport,
        ExploitPlan,
        TriageReport,
        SourceReport,
        SourceDefence,
        SourceVerdict,
        SecurityAnswer,
        SealedScenarios,
        MissionPlan,
        CharterActions,
        Postmortem,
    )
}
