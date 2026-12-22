from __future__ import annotations

import time

from ..config import Factory
from .base import STATUS_FOR_STATE, Comment, Issue, Tracker, TrackerUnavailable
from .local import LocalTracker

__all__ = ["STATUS_FOR_STATE", "Comment", "Issue", "LocalTracker", "Tracker", "TrackerUnavailable", "make_tracker"]


def make_tracker(factory: Factory, clock=time.time) -> Tracker:
    from ..integrations import apply_overrides

    apply_overrides(factory)  # settings an admin saved in the console win over factory.yaml
    spec = factory.spec.tracker
    if spec.kind == "local":
        return LocalTracker(factory.path(factory.spec.paths.tracker_db), bot=spec.bot, clock=clock)
    if spec.kind == "github":
        from .github import GitHubTracker

        gh = spec.github
        return GitHubTracker.from_keychain(gh.repos, gh.token_keychain, gh.label, gh.login)
    from .jira import JiraTracker

    return JiraTracker.from_keychain(spec.jira.site, spec.jira.email, spec.jira.token_keychain, bot=spec.bot)
