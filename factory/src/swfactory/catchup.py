"""Keep a pull request mergeable while it waits for review.

Main moves while a person is busy. Each poll of a waiting ticket asks git, in the host's own clone and without touching
the branch, whether main still merges cleanly:

* Conflict: main is merged into the ticket's worktree, the Dev gets the conflicted files whole, and the ticket goes back
  through implement and verify to the same pull request.
* No conflict, but main changed a file this ticket changed too: both can be right alone and wrong together, so main is
  merged in and the ticket is verified again. Not once it is approved: a push could cost the reviewer their approval.
* Anything else is left alone. A pull request that is only behind main merges fine.

The branch gets a merge commit, so what a reviewer has read stays in the history. The factory still never merges a pull
request. After the merge, `profile_base` is the main commit that was merged: the change is what differs from it, and the
rules in the repo profile are main's current ones.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import db
from .workspace import GIT_HARDENING, WorkspaceError, _git, branch_for

_MARKER = re.compile(r"^(<{7}|>{7})( |$)", re.M)


def would_conflict(clone: Path, ours: str, theirs: str) -> list[str]:
    """The files that would conflict, worked out by git in memory: no worktree is touched."""
    p = subprocess.run(
        ["git", *GIT_HARDENING, "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs],
        cwd=clone,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if p.returncode not in (0, 1):
        raise WorkspaceError(f"git merge-tree failed: {p.stderr.strip()[-500:]}")
    return p.stdout.splitlines()[1:] if p.returncode else []


def leftovers(path: Path, files: list[str]) -> list[str]:
    """Which of these files still hold conflict markers."""
    out = []
    for rel in files:
        p = path / rel
        if p.is_file() and not p.is_symlink() and _MARKER.search(p.read_text(errors="replace")):
            out.append(rel)
    return out


def refuse_leftovers(t, path: Path) -> None:
    left = leftovers(path, (t.flags.get("catch_up") or {}).get("conflicts", []))
    if left:
        raise WorkspaceError(
            f"{', '.join(left)}: conflict markers are still in the file. Keep what both sides meant and remove every "
            "<<<<<<<, ======= and >>>>>>> line."
        )


def _merge(path: Path, main: str) -> list[str]:
    """Merge main into the worktree without committing. Returns the conflicted files."""
    if _git(path, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", check=False).strip():
        _git(path, "merge", "--abort")  # a crash between the merge and the ticket's flags: start it again
    if _git(path, "status", "--porcelain").strip():
        raise WorkspaceError("the worktree has changes that are not in the pull request")
    _git(path, "merge", "--no-commit", "--no-ff", "--quiet", main, check=False)
    if not _git(path, "rev-parse", "--verify", "--quiet", "MERGE_HEAD", check=False).strip():
        raise WorkspaceError("main could not be merged into the branch")
    return [f for f in _git(path, "diff", "--name-only", "--diff-filter=U").splitlines() if f]


def _pushed_by_someone_else(path: Path, key: str) -> bool:
    remote = _git(path, "ls-remote", "origin", f"refs/heads/{branch_for(key)}").split()
    return not remote or remote[0] != _git(path, "rev-parse", "HEAD").strip()


def _note(line, t, why: str):
    """Record why the pull request was left alone: once for each reason, not on every poll."""
    if t.flags.get("catch_up_note") != why:
        line.set_flags(t, catch_up_note=why)
        db.event(line.con, t.key, "catch_up_skipped", line.clock(), why=why)


def keep_current(line, t, approved: bool = False) -> None:
    """One look at main for a ticket whose pull request is open. Moves the ticket only when there is work to do."""
    spec = line.f.spec.catch_up
    if not spec.enabled:
        return None
    repo = line.repo_spec(t)
    path = line.workspace.worktree(t.key)
    try:
        main = line.workspace.head_of(repo.url, repo.default_branch)
        if main == t.flags.get("main_seen") or not path.exists():
            return None  # nothing new; or the worktree is gone, and a fresh one would not hold this ticket's work
        clone = line.workspace.clone_dir(repo.url)
        head = _git(path, "rev-parse", "HEAD").strip()
        base = _git(clone, "merge-base", head, main).strip()
        conflicts = would_conflict(clone, head, main)
        mine = set(line.workspace.files_between(repo.url, base, head))
        both = sorted(mine & set(line.workspace.files_between(repo.url, base, main)))
    except (WorkspaceError, subprocess.TimeoutExpired) as e:
        return _note(line, t, str(e)[:300])
    if not conflicts and (approved or not both):
        line.set_flags(t, main_seen=main)
        return None
    if t.flags.get("catch_ups", 0) >= spec.max_updates:
        line.set_flags(t, main_seen=main)
        line.post(
            line.ticket(t.key),
            f"catch-up:limit:{t.flags.get('catch_ups', 0)}",
            f"Main has moved under this pull request {spec.max_updates} times since it opened, and "
            f"{'conflicts' if conflicts else 'overlaps'} with it again. Please review and merge it, or resolve it by "
            "hand: it is not updated any more.",
        )
        return None
    try:
        if _pushed_by_someone_else(path, t.key):
            return _note(line, t, "someone else pushed to the branch, so it is theirs to update")
        found = _merge(path, main)
        no_text = [f for f in found if not leftovers(path, [f])]
    except (WorkspaceError, subprocess.TimeoutExpired) as e:
        return _note(line, t, str(e)[:300])
    if no_text:  # deleted on one side, or not text: there is nothing to edit into shape, somebody has to choose
        _git(path, "merge", "--abort")
        line.set_flags(t, main_seen=main)
        line.post(
            line.ticket(t.key),
            f"catch-up:choose:{main[:12]}",
            f"Main and this pull request disagree about {', '.join(no_text)} (deleted or replaced on one side). Please "
            "choose one on the pull request.",
        )
        return None
    evidence = [
        {
            "check": f"merge conflict in {f}",
            "output_tail": "Main changed the same lines while this waited for review. The file has both versions "
            "between conflict markers: keep what both sides meant and remove the markers. Change nothing else.",
        }
        for f in found
    ]
    line.set_flags(
        t,
        main_seen=main,
        catch_up={"main": main, "conflicts": found, "both": both},
        catch_ups=t.flags.get("catch_ups", 0) + 1,
        catch_up_note=None,
        rework=0,  # a fresh start: main moving is not the Dev's failure
        profile_base=main,
        profile_sha=None,
        installed=None,  # main may have changed the dependencies
        evidence=evidence or None,
        show_full=found or None,
        recipe_applied=True,
    )
    db.event(line.con, t.key, "caught_up", line.clock(), main=main, conflicts=found, both=both)
    if found:
        return line.transition(
            line.ticket(t.key), "implement", "main_conflicts", why=f"main conflicts in {len(found)} files"
        )
    return line.transition(
        line.ticket(t.key), "verify", "main_moved", why=f"main changed {len(both)} files this ticket changes too"
    )


def commit_note(t) -> str:
    """For the commit message: what main was merged and how."""
    c = t.flags.get("catch_up")
    if not c:
        return ""
    how = f"resolved conflicts in {', '.join(c['conflicts'])}" if c["conflicts"] else "no conflicts"
    return f"\n\nMerged main at {c['main'][:12]} ({how}) and verified again."


