"""A repo's profile (swf_records.profile), read from a worktree or from a commit that was reviewed."""

from __future__ import annotations

from pathlib import Path

from swf_records.profile import (  # noqa: F401 - also read from here
    Commands,
    FlagsProfile,
    RepoProfile,
    SealedSpec,
    VisualProfile,
    parse_profile,
)


def load_profile(worktree: Path, rel: str = ".factory/profile.yaml", sandbox: bool = False) -> RepoProfile:
    return parse_profile((worktree / rel).read_text(), sandbox)


def load_profile_at(worktree: Path, commit: str, rel: str = ".factory/profile.yaml", sandbox: bool = False):
    """The profile as a reviewed commit has it, read through the factory's own git dir (SEC-2).

    A ticket's worktree is writable from the sandbox, so its copy of the profile (sensitive paths, the commands verify
    runs, where sealed scenarios go) cannot be trusted mid-ticket. Returns (profile, sha256 of the text)."""
    import hashlib

    from .workspace import _git

    text = _git(worktree, "show", f"{commit}:{rel}")
    return parse_profile(text, sandbox), hashlib.sha256(text.encode()).hexdigest()
