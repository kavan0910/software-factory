"""What the factory asks of a part, so that a part can be left out or replaced. A stand-in needs this package only.

A part is named in `factory.yaml` (`subsystems:`). `builtin` is ours, `off` is none, and `package.module:make` is any
other: `make(settings)` returns an object with the methods below. `swf_records.testing` has the tests it must pass.

What a part raises never stops the line. A question it could not answer goes to a person, and a check it could not do is
shown as not done, so a part should raise rather than guess.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from .models import Change, Check, Finding, Plan
from .releases import ReleaseProfile
from .replies import Change as Edits
from .replies import Question, TechReview


@dataclass(frozen=True)
class Repo:
    name: str
    url: str
    branch: str = "main"


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    repos: tuple[str, ...] = ()
    born: float = 0  # another project may take the id of a deleted one: this tells them apart


@dataclass(frozen=True)
class Subject:
    """What an agent is about to work on. `project` is None for work that is in no project."""

    project: str | None
    repo: str
    text: str


@dataclass
class Questions:
    ask: list[str] = field(default_factory=list)  # each one waits for a person before the plan goes on
    # {"METHOD /path": callers} for each route the plan breaks on purpose: who the person was told of
    told: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Verdict:
    """`check.detail` may be shown in public. `evidence` goes back to whoever wrote the change, and `hold` is what a
    person must decide."""

    check: Check
    evidence: list[dict] = field(default_factory=list)
    hold: str = ""
    data: dict = field(default_factory=dict)


@dataclass
class Checkout:
    path: Path  # the change, not committed. Code an agent wrote: read it through git, never run or follow it
    base: str  # the commit it started from


@dataclass
class Agreed:
    """What the person who approved the plan has already said yes to."""

    breaks: dict[str, list[str]] = field(default_factory=dict)  # Questions.told, as it was then
    asked: str = ""  # the text of the questions they answered


# (caller, its commit, read a file of it at that commit, the change's tree) -> {"result": ..., "cmd"?, "tail"?}
# Runs the caller's own contract check, in the factory's sandbox.
Contract = Callable[[str, str, Callable[[str], str], str], dict]
Want = Literal["decisions", "map", "files"]


@runtime_checkable
class Knowledge(Protocol):
    """What the team knows: documents, a map of who calls whom, and decisions."""

    def know(self, read: Callable[[], tuple[Iterable[Project], Iterable[Repo]]]) -> None:
        """The projects and repos there are now. `read` gives them; call it once nobody else can write here, so an
        older answer never replaces a newer one. What belonged to a project that is gone is served to nobody."""

    def passages(self, about: Subject) -> list[dict]:
        """What the project's documents say about this, best first: {source, text, ...}."""

    def context(self, about: Subject, want: set[Want]) -> dict:
        """More inputs for an agent, each under its own name. Nothing to say: nothing in it."""

    def questions(self, plan: Plan, project: str | None) -> Questions:
        """What a person must decide before this plan goes on."""

    def callers(
        self, change: Change, project: str | None, at: Checkout, agreed: Agreed, contract: Contract
    ) -> Verdict | None:
        """Does the change break somebody who calls this repo? None: nobody could."""

    def designs(self, change: Change, project: str | None, agreed: Agreed) -> Verdict | None:
        """Does it build on a design that was meant to be temporary, without anybody having been asked?"""

    def tick(self) -> None:
        """Called every few seconds, for upkeep. Keep it short; whatever fails is for this part to record."""


# ------------------------------------------------------------------------------------------------ security


@dataclass
class Attacked:
    """What the attacks on a change showed. `evidence` goes back to whoever wrote the change: which operation, and what
    it lets through, never how. `summary` is counts only, since a pull request may be public."""

    evidence: list[dict] = field(default_factory=list)  # {"check", "output_tail"}: each one sends the change back
    summary: dict = field(default_factory=dict)  # empty: there was nothing to attack
    unsure: bool = False  # a known flaw could not be checked: a person decides, never a guess


@runtime_checkable
class Security(Protocol):
    """Finds flaws and shows them: attacks on a throwaway copy, scanners, and a review of the source.

    `repo` is always the name of one. Findings are private: nothing here may put one where others can read it."""

    def check(self, ticket: str, repo: str, tree: Path, out: Path, changed: list[str]) -> Attacked:
        """Attack a change that is not merged yet. `tree` is the change, `out` a private folder for what is kept."""

    def close(self, ticket: str, repo: str) -> str:
        """After the merge: is the flaw this ticket was filed for gone from main? `none`: it was not filed for one.
        `fixed`, `reproduced` (it still works), or `unsure` (it could not be tried: ask again later)."""

    def merged(self, ticket: str, repo: str, files: list[str], routes: int) -> None:
        """A change was merged that touched these files and could reach this many routes."""

    def goal(self, repo: str, severity: str) -> dict:
        """How many flaws are open at this severity or over: {value, evidence: [{signal, title, detail}]}."""

    def filed(self, signal: str, ticket: str) -> None:
        """A ticket was made for one of `goal`'s signals."""

    def findings(self, repos: list[str]) -> list[Finding]:
        """What is known about these repos. A drill's planted flaws are not findings."""

    def tick(self) -> None:
        """Called every few seconds, for upkeep. Keep it short: a scan runs in a process of its own."""


# ------------------------------------------------------------------------------------------------ planning


class Ask(Protocol):
    """How a part asks the agent for one piece of work: the PM (`pm`), the technical PM (`tpm`), the Lead (`lead`).
    A part with agents of its own need not use it. Let what it raises through: it is how a budget stops the work."""

    def __call__(self, role: str, stage: str, inputs: dict) -> Any:
        """One of swf_records.replies, checked."""


@dataclass
class Request:
    """What somebody asked for. `ticket` is {key, title, description, type, repo, creator}, and `mission` when it is
    a piece of something larger. `lessons` are what earlier work taught."""

    ticket: dict
    lessons: list[dict] = field(default_factory=list)


@dataclass
class Unclear:
    """What nobody can know from the request. Each question carries the answer the part expects: whoever asks it seals
    that before the question is posted, and never shows it."""

    questions: list[Question] = field(default_factory=list)
    technical: list[Question] = field(default_factory=list)  # about how, and none that `questions` already asks
    about: TechReview | None = None  # what kind of work it is, and how big. The first round only


@runtime_checkable
class Planning(Protocol):
    """Turns a request into a plan. It proposes and nothing more: who is asked, what is posted, which files are
    sensitive and who approves are decided by whoever runs it, whatever the plan says about itself."""

    def clarify(self, ask: Ask, work: Request, round: int, unanswered: list[dict], repos: list[str]) -> Unclear:
        """What to ask before a spec can be written. `unanswered` was asked before and not answered. `repos`: the
        project has these, and the work may need more than one."""

    def spec(
        self, ask: Ask, work: Request, answers: list[dict], assumed: list[dict], feedback: str, previous: Plan | None
    ) -> Plan:
        """What will be true when it is done: a plan with criteria and no subtasks yet. `feedback` is what a person
        said about `previous`."""

    def plan(
        self, ask: Ask, work: Request, agreed: Plan, sensitive: list[str], feedback: str, previous: Plan | None
    ) -> Plan:
        """How it will be built. `agreed` is the spec a person approved, and `agreed.size` the first guess at its size.
        `sensitive` are globs of files a person must approve a change to."""


# ------------------------------------------------------------------------------------------------ release


class StagingError(RuntimeError):
    """This version did not come up. The message goes on the ticket."""


@dataclass
class Live:
    """A version that is up. `ref` is how the part finds it again: a container, a process, or its address."""

    ref: str
    port: int = 0  # on this computer, when `ref` is not an address
    logs: str = ""  # a file, when that is where they are

    @property
    def url(self) -> str:
        return self.ref if self.ref.startswith(("http://", "https://")) else f"http://127.0.0.1:{self.port}"


@runtime_checkable
class Releasing(Protocol):
    """Puts a version on staging and shows how it does. It measures and nothing more: whoever runs it decides what
    stays up, and opens the incident. Never production, and never real users."""

    kind: str  # what the record of the release says about where it is

    def start(self, id: int, tree: Path, how: ReleaseProfile, env: dict[str, str]) -> Live:
        """Build and start what is in `tree`, and wait until it answers. StagingError when it does not, with nothing
        left behind. `id` is unique here; starting one that is up replaces it."""

    def canary(
        self, live: Live, how: ReleaseProfile, journeys: int, tag: str = "", budget: float | None = None
    ) -> dict:
        """Send it the journeys the repo declares: {requests, errors, error_rate, p95_ms, failures, stopped_early,
        planned}. A failure is {method, path, status, body, json}, at most a few. No answer, or a 5xx, is an error.
        `tag` tells this run's data apart. With `budget`, stop once more than that share has failed."""

    def alive(self, live: Live) -> bool: ...

    def logs(self, live: Live) -> str:
        """The end of what it wrote; empty when it is gone."""

    def stop(self, live: Live) -> None:
        """Take it down. One that is gone already is not an error."""


# ------------------------------------------------------------------------------------------------ execution


class Look(Protocol):
    """The ticket's checkout, to read. There is no way to write to it: what a part wants changed, it returns."""

    def files(self) -> list[str]: ...

    def read(self, path: str) -> str | None:
        """The whole file; None when it is not there or not yours to see."""


@dataclass
class Job:
    """One round of building. The first has no evidence; a later one says what failed, and nothing that is hidden from
    whoever builds."""

    ticket: dict  # as in Request
    plan: Plan  # approved
    look: Look
    patterns: str = ""  # how this repo does things
    files: dict[str, str] = field(default_factory=dict)  # the ones the plan names, and those most like the request
    partial: dict[str, str] = field(default_factory=dict)  # which of these are cut, and how
    loop: int = 0
    sensitive: list[str] = field(default_factory=list)  # globs; allowed only when plan.touches_sensitive
    evidence: list[dict] = field(default_factory=list)  # {"check", "output_tail"}: what failed the last time
    so_far: str = ""  # the diff of the rounds before this one
    so_far_cut: str = ""  # what is missing from it
    chore: dict | None = None  # {name, title, prompt, paths}: a standing recipe it follows


@runtime_checkable
class Building(Protocol):
    """Writes the change an approved plan asks for. Its edits go through the same rules as anybody's, and it never says
    whether they are good: whoever runs it checks them, and comes back with what failed."""

    def build(self, ask: Ask, job: Job) -> Edits: ...


class NoAnswer(RuntimeError):
    """The model answered with something that can't be used, or refused."""


class NoBudget(RuntimeError):
    """The money for today, or for this, is spent."""


@dataclass
class Answer:
    out: Any  # one of swf_records.replies, checked
    cost_usd: float = 0
    scripted: bool = False  # not a real model


class Model(Protocol):
    """How a part asks a model. Whoever hands it in owns the prompts, the keys, the budget and the record of calls."""

    parallel: bool  # may be called from several threads at once

    def ask(self, key: str, role: str, inputs: dict) -> Answer:
        """`key` groups the calls of one piece of work. Raises NoAnswer or NoBudget."""

    def spent(self, keys: list[str], real: bool = False) -> float:
        """What these pieces of work cost so far, their sub-keys (`KEY-...`) too. `real`: leave scripted ones out."""
