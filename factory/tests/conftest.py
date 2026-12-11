from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from swfactory import db
from swfactory.config import load_factory
from swfactory.harness.fake import FakeHarness
from swfactory.orchestrator import Orchestrator
from swfactory.tracker.local import LocalTracker

ROOT = Path(__file__).resolve().parents[1]
HOUR = 3600.0


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, hours: float) -> None:
        self.t += hours * HOUR


@pytest.fixture
def factory_root(tmp_path: Path) -> Path:
    """A private copy of the factory definition, so tests can edit it and keep state out of the repo."""
    dst = tmp_path / "factory"
    shutil.copytree(
        ROOT,
        dst,
        ignore=shutil.ignore_patterns(
            ".venv*", "*.nosync", "__pycache__", ".pytest_cache", "tests", "src", "sandbox", ".ruff_cache", "uv.lock"
        ),
    )
    return dst


class Line:
    """A factory line wired to a local tracker, a fake model and a fake clock."""

    def __init__(self, root: Path, script=None):
        self.clock = Clock()
        self.f = load_factory(root)
        self.con = db.connect(":memory:")
        self.tracker = LocalTracker(":memory:", bot=self.f.spec.tracker.bot, clock=self.clock)
        self.harness = FakeHarness(script)
        self.notes: list[tuple[str, str]] = []
        self.orch = Orchestrator(
            self.f,
            self.con,
            self.tracker,
            self.harness,
            clock=self.clock,
            notify=lambda title, msg: self.notes.append((title, msg)),
        )

    def ticket(
        self,
        title="Filter tasks by status and priority",
        desc="Users need to filter the task list so they can focus on what matters.",
        reporter="alice",
        issue_type="Story",
    ) -> str:
        return self.tracker.create("FACT", title, desc, reporter, issue_type, assignee=self.f.spec.tracker.bot).key

    def say(self, key: str, text: str, author: str = "alice") -> None:
        self.tracker.add_comment(key, text, author=author)

    def tick(self) -> dict:
        return self.orch.tick()

    def state(self, key: str) -> str:
        return self.orch.ticket(key).state

    def bot_comments(self, key: str) -> list[str]:
        return [c.body for c in self.tracker.comments(key) if c.author == self.f.spec.tracker.bot]

    def transitions(self, key: str) -> list[tuple[str | None, str]]:
        return [
            (r["from_state"], r["to_state"])
            for r in self.con.execute("SELECT * FROM transitions WHERE ticket = ? ORDER BY id", (key,))
        ]

    def events(self, kind: str) -> list:
        return self.con.execute("SELECT * FROM events WHERE kind = ?", (kind,)).fetchall()


@pytest.fixture
def line(factory_root: Path) -> Line:
    return Line(factory_root)


@pytest.fixture
def make_line(factory_root: Path):
    return lambda script=None: Line(factory_root, script)
