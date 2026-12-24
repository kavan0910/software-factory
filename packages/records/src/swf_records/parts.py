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
from typing import Literal, Protocol, runtime_checkable

from .models import Change, Check, Plan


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
