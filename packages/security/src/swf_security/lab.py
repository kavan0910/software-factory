"""What the security part works with. Whoever uses it hands these in: a factory, or the command line on its own."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from swf_records.parts import Model, NoAnswer
from swf_records.replies import Edit

from .settings import Settings


class Code(Protocol):
    """Throwaway copies of a repo's main branch."""

    def throwaway(self, repo: str, key: str) -> Path: ...

    def edit(self, tree: Path, edits: list[Edit]) -> None: ...

    def remove(self, repo: str, key: str) -> None: ...


class Desk(Protocol):
    """Where a proven flaw becomes somebody's work. It must refuse a tracker that anyone can read."""

    def file(self, title: str, body: str, severity: str, repo: str, exercise: bool) -> tuple[str | None, str]:
        """(the ticket, "") or (None, why there is none)."""


class Proc(Protocol):
    def poll(self) -> int | None: ...


def quiet(ticket: str | None, kind: str, at: float, **detail) -> None:
    pass


@dataclass
class Lab:
    con: Any  # a database made by `tables`
    home: Path  # the team's folder: scopes, plants, staging/Dockerfile.app
    runs: Path  # private: what was sent, and what came back
    repos: Callable[[], Collection[str]]
    code: Code
    settings: Any = field(default_factory=Settings)  # ours, or anything with the same names
    model: Model | None = None  # None: scanners and stored attacks only, and the results say so
    desk: Desk | None = None
    note: Callable[..., None] = quiet  # (ticket, kind, at, **detail): what happened, for whoever keeps a log
    lesson: Callable[[str, str, str | None, int, float], None] = lambda text, repo, ticket, finding, now: None
    clock: Callable[[], float] = time.time
    start_scan: Callable[[str, bool], Proc] | None = None  # (repo, review): in a process of its own, for `tick`
    scanning: Proc | None = None

    def spent(self, keys: list[str], real: bool = False) -> float:
        return self.model.spent(keys, real) if self.model and keys else 0.0

    def need_model(self) -> Model:
        if self.model is None:
            raise NoAnswer("there is no model here to ask")
        return self.model
