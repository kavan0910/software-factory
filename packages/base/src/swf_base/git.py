"""Git on the host, near code an agent may have written: the settings it always runs with, and how to find a
worktree's real git folder without believing the worktree."""

from __future__ import annotations

import glob
from pathlib import Path


class WorkspaceError(RuntimeError):
    pass


# Host git never runs repository-controlled code: no hooks, no fsmonitor command.
GIT_HARDENING = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]


def _work_root(cwd: Path) -> Path | None:
    """The managed worktree containing cwd: <root>/work/<name>, next to <root>/repos. The outermost match wins, so
    directories the sandbox creates inside a worktree (a nested work/ or repos/) can never be mistaken for it."""
    cwd = Path(cwd).resolve()
    hits = [p for p in [cwd, *cwd.parents] if p.parent.name == "work" and (p.parent.parent / "repos").is_dir()]
    return hits[-1] if hits else None


def trusted_gitdir(work_root: Path) -> Path:
    """The git admin dir for a factory worktree, found from the host-only clone, never from the worktree's own .git.

    A worktree is bind-mounted read-write into the sandbox, so its `.git` file (or a `.git` directory put in its
    place) is attacker-controlled: following it would let sandboxed code choose the git config, hooks and credential
    helpers that host git uses. Each clone's `.git/worktrees/<name>/gitdir` file lives on the host only and names the
    worktree it belongs to, so we look the worktree up there; raises when no clone claims it. Git names <name> after
    the worktree's folder, so those are read first; only the content decides, and the rest are still tried."""
    repos = work_root.parent.parent / "repos"
    want = work_root / ".git"
    for name in (f"{glob.escape(work_root.name)}*", "*"):
        for gitdir_file in repos.glob(f"*/.git/worktrees/{name}/gitdir"):
            try:
                if Path(gitdir_file.read_text().strip()).resolve() == want:
                    return gitdir_file.parent
            except OSError:
                continue
    raise WorkspaceError(f"no trusted git dir for {work_root}: refusing to follow its .git")
