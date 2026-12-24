"""The record formats, version 1. Times are seconds since 1970 (UTC). An empty value means "not known", never "none":
where the difference matters there is a field that says so."""

from __future__ import annotations

from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

Size = Literal["S", "M", "L", "XL"]
Severity = Literal["critical", "high", "medium", "low"]


class Part(BaseModel):
    """Unknown fields are kept, so passing a record on never loses what a newer writer put in it."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)


class Record(Part):
    kind_: ClassVar[str] = ""
    version_: ClassVar[int] = 1


class Component(Record):
    """A piece of the system: a service, an app, a library, or something outside that the others need."""

    kind_ = "component"
    schema_: Literal["factory.component/1"] = Field("factory.component/1", alias="schema")
    name: str = Field(min_length=1, max_length=200)
    repo: str = Field("", max_length=300, description="The repo that holds it; empty for something outside")
    kind: str = Field("", max_length=40, description="service, app, library, job, external, ...")
    owner: str = Field("", max_length=200)
    purpose: str = Field("", max_length=600)
    depends_on: list[str] = Field([], description="Names of other components")
    provides: list[str] = Field([], description="Package names other components install")
    hosts: list[str] = Field([], description="Where it runs: the addresses it answers on")
    serves: list[str] = Field([], description="Routes it answers, as `METHOD /full/path/{x}`")
    calls: list[str] = Field([], description="Routes it calls on other components")
    commit: str = Field("", description="The commit this was read from")


class Decision(Record):
    """A design choice and why it was made. Only an `active` one holds, and only a person makes one active."""

    kind_ = "decision"
    schema_: Literal["factory.decision/1"] = Field("factory.decision/1", alias="schema")
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=300)
    context: str = Field("", description="What the system does today, and why")
    status: Literal["proposed", "active", "superseded", "retired"] = "proposed"
    temporary: bool = False
    target: str = Field("", description="Temporary only: the design that should replace it")
    review_by: str = Field("", description="Temporary only: YYYY-MM-DD, the day to look at it again")
    review_when: str = Field("", description="Temporary only: the condition to look at it again")
    repo: str = Field("", description="Empty: the whole project")
    paths: list[str] = Field([], description="The files it is about, as globs; empty: all of them")
    supersedes: str = Field("", description="The id of the decision it replaces")
    proposed_by: str = ""
    proposed_at: float | None = None
    decided_by: str = ""
    decided_at: float | None = None


class Criterion(Part):
    given: str
    when: str
    then: str


class Subtask(Part):
    id: str
    title: str
    owner: str = ""
    files: list[str] = []
    criteria: list[int] = Field([], description="Which acceptance criteria it serves, counted from 1")


class DecisionAnswer(Part):
    decision: str = Field(description="The decision's id")
    answer: Literal["follow", "move"] = Field(description="follow: build on it as it is. move: change it to its goal")
    why: str = ""


class PatternBreak(Part):
    """Where the plan leaves the way this repo does things, and what that is meant to bring."""

    pattern: str
    justification: str = ""
    expected_gain: str = ""
    measured_by: str = ""


class ApiBreak(Part):
    route: str = Field(description="METHOD /full/path")
    why: str


class Plan(Record):
    """What was asked for, how it will be built, and who approved it."""

    kind_ = "plan"
    schema_: Literal["factory.plan/1"] = Field("factory.plan/1", alias="schema")
    ticket: str = Field(min_length=1, max_length=100)
    repo: str
    title: str
    summary: str = ""
    criteria: list[Criterion] = []
    assumptions: list[str] = []
    out_of_scope: list[str] = []
    abuse_cases: list[str] = Field([], description="What the change must refuse")
    subtasks: list[Subtask] = []
    size: Size | None = None
    touches_sensitive: bool = False
    touches_schema: bool = False
    flag: str = Field("", description="The feature flag the change ships behind, if any")
    risks: list[str] = []
    decisions: list[DecisionAnswer] = []
    breaks: list[ApiBreak] = Field([], description="Routes it removes or narrows on purpose")
    pattern_breaks: list[PatternBreak] = []
    revision: int = Field(1, ge=1)
    status: Literal["draft", "approved"] = "draft"
    approved_by: str = ""
    approved_at: float | None = None


class Check(Part):
    """One piece of evidence. `skipped` and `unavailable` are not passes: nobody may read them as one."""

    name: str
    status: Literal["pass", "fail", "warn", "skipped", "unavailable"]
    detail: str = ""


class Change(Record):
    """A branch, what it touches, and the evidence that it works. It is shown where code is reviewed, so it never says
    what a security check found: that is a `finding`, which is private."""

    kind_ = "change"
    schema_: Literal["factory.change/1"] = Field("factory.change/1", alias="schema")
    ticket: str = ""
    repo: str
    branch: str
    base: str = "main"
    base_commit: str = ""
    commit: str = ""
    summary: str = ""
    files: list[str] = []
    checks: list[Check] = []
    ready: bool = Field(False, description="Every check that had to pass has passed")
    url: str = Field("", description="The pull request")


class Proof(Part):
    """How to show that a flaw is real, and what happened the last time somebody tried."""

    kind: str = Field("", description="How it is shown: http, browser, source, ...")
    where: str = Field("", description="Where the steps are kept. Private: never the steps themselves")
    still_works: bool | None = Field(None, description="None: not tried again since it was found")
    checked_at: float | None = None


class Finding(Record):
    """A flaw. Private: it stays with the people who look after the system, never in a public tracker or change."""

    kind_ = "finding"
    schema_: Literal["factory.finding/1"] = Field("factory.finding/1", alias="schema")
    private: Literal[True] = True
    id: str = Field(min_length=1, max_length=100)
    repo: str = ""
    source: str = Field(description="What found it: attack, review, the name of a scanner")
    severity: Severity
    cwe: str = ""
    title: str
    why: str = ""
    fix: str = ""
    file: str = ""
    line: int | None = None
    operations: list[str] = Field([], description="Routes it was shown on")
    proven: bool = Field(False, description="It was made to happen, not only read in the code")
    proof: Proof | None = None
    status: Literal["open", "unsure", "filed", "fixed", "regressed", "dismissed"] = Field(
        "open", description="unsure: nobody could show it is real. regressed: it was fixed and is back"
    )
    ticket: str = ""
    found_at: float | None = None
    fixed_at: float | None = None


class Health(Part):
    requests: int | None = None
    errors: int | None = None
    error_rate: float | None = None
    p95_ms: float | None = None


class Release(Record):
    """A version that was put live, and how it did."""

    kind_ = "release"
    schema_: Literal["factory.release/1"] = Field("factory.release/1", alias="schema")
    id: str = Field(min_length=1, max_length=100)
    ticket: str = ""
    repo: str
    commit: str
    status: Literal["deploying", "canary", "released", "rolled_back", "superseded", "failed", "skipped"]
    where: str = Field("", description="The address it was put on")
    health: Health = Health()
    started_at: float | None = None
    decided_at: float | None = None


KINDS: dict[str, type[Record]] = {m.kind_: m for m in (Component, Decision, Plan, Change, Finding, Release)}


def schema_of(kind: str) -> dict[str, Any]:
    """The JSON Schema, for readers that are not written in Python."""
    m = KINDS[kind]
    out = m.model_json_schema(by_alias=True)
    out["required"] = sorted({"schema", *out.get("required", [])})
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"factory.{kind}/{m.version_}", **out}
