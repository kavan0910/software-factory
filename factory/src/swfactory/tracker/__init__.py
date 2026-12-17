from __future__ import annotations

import time

from ..config import Factory
from .base import STATUS_FOR_STATE, Comment, Issue, Tracker
from .local import LocalTracker

__all__ = ["STATUS_FOR_STATE", "Comment", "Issue", "LocalTracker", "Tracker", "make_tracker"]


def make_tracker(factory: Factory, clock=time.time) -> Tracker:
    from ..integrations import apply_overrides

    apply_overrides(factory)  # settings an admin saved in the console win over factory.yaml
    spec = factory.spec.tracker
    if spec.kind == "local":
        return LocalTracker(factory.path(factory.spec.paths.tracker_db), bot=spec.bot, clock=clock)
    from .jira import JiraTracker

    return JiraTracker.from_keychain(spec.jira.site, spec.jira.email, spec.jira.token_keychain, bot=spec.bot)
