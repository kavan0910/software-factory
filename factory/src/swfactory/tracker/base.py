"""The tracker interface (layer 06). Only the orchestrator talks to the tracker; agents never do, so no tokens are
spent on tracker tool schemas. Implementations: LocalTracker (built-in stand-in), JiraTracker (Jira Cloud) and
GitHubTracker (GitHub Issues).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class TrackerUnavailable(ConnectionError):
    """The tracker can't be used right now (rate limit, outage, sign-in). A ConnectionError, so retry.py counts it as
    network: the line backs off and never holds a ticket for it."""


@dataclass(frozen=True)
class Issue:
    key: str
    project: str
    issue_type: str
    title: str
    description: str
    reporter: str
    assignee: str | None
    status: str
    updated: float
    priority: str = ""


@dataclass(frozen=True)
class Comment:
    id: str
    issue: str
    author: str
    body: str
    created: float
    mentions: tuple[str, ...] = field(default_factory=tuple)
    own: bool = False  # the tracker knows the factory itself wrote this, so it is never a person's reply
    writer: bool | None = None  # the author can write to the repo; None where the tracker has no such idea


class Tracker(Protocol):
    bot: str

    def search_assigned(self, projects: list[str], issue_types: list[str]) -> list[Issue]:
        """Issues assigned to the bot in the allowed projects and types. No model is called (the poller is code)."""
        ...

    def get_issue(self, key: str) -> Issue: ...

    def comments(self, key: str, after_id: str | None = None) -> list[Comment]:
        """Comments in creation order, optionally only those after a given comment id."""
        ...

    def add_comment(self, key: str, body: str, mention: str | None = None) -> Comment: ...

    def set_status(self, key: str, status: str) -> None: ...

    def linked_bugs(self, key: str, since: float) -> list[Issue]:
        """Bug tickets created after `since` that mention `key` (used by the 14-day monitor)."""
        ...


# Tracker statuses the factory sets (the plan's FACT project adds the three "Awaiting / Blocked" ones).
STATUS_FOR_STATE = {
    "awaiting-creator": "Awaiting creator",
    "awaiting-approval": "Awaiting approval",
    "awaiting-plan-approval": "Awaiting approval",
    "awaiting-mission-approval": "Awaiting approval",
    "mission": "In Progress",
    "blocked": "Blocked – needs info",
    "escalated": "Blocked – needs info",
    "over-budget": "Blocked – needs info",
    "implement": "In Progress",
    "awaiting-review": "In Review",
    "merged": "Done",
    "rejected": "Won't Do",
}
