"""Per-ticket git workspaces (layer 02): one clone per repo, one worktree + branch per ticket.

    ws = Workspace(work_root)
    path = ws.checkout("FACT-1", repo_url, "main")     # worktree on branch factory/fact-1, from origin/main
    ws.apply(path, edits, allowed)                      # Dev's edits, path-checked
    ws.diff(path) · ws.commit(path, msg) · ws.push(path) · ws.remove("FACT-1")

Credentials never enter a worktree: clone/fetch/push run on the host through the git credential helper (gh).
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from pathlib import Path

from .schemas import Edit

# Artifacts that tests, installs and builds create; excluded from every ticket's change.
GENERATED = [
    "__pycache__/",
    "*.pyc",
    ".pytest_cache/",
    ".ruff_cache/",
    ".venv/",
    ".venv.nosync/",
    "node_modules/",
    "dist/",
    "build/",
    "coverage/",
    ".coverage",
    "test-results/",
    "playwright-report/",
    "perf/results/",
    "lighthouse-results/",
    ".lighthouseci/",
    "graphify-out/",
    "*.db",
    "*.sqlite",
]


class WorkspaceError(RuntimeError):
    pass


def branch_for(ticket: str) -> str:
    return "factory/" + re.sub(r"[^a-z0-9-]+", "-", ticket.lower())


def _git(cwd: Path, *args: str, check: bool = True, timeout: int = 300) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise WorkspaceError(f"git {' '.join(args)} failed: {p.stderr.strip()[-1500:]}")
    return p.stdout


class Workspace:
    def __init__(self, root: str | Path, identity: tuple[str, str] = ("Software Factory", "factory@localhost")):
        self.root = Path(root)
        self.identity = identity

    def clone_dir(self, repo_url: str) -> Path:
        name = repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
        return self.root / "repos" / name

    def worktree(self, ticket: str) -> Path:
        return self.root / "work" / ticket

    def checkout(self, ticket: str, repo_url: str, base: str, branch: str | None = None) -> Path:
        clone = self.clone_dir(repo_url)
        if not (clone / ".git").exists() and not (clone / "HEAD").exists():
            clone.parent.mkdir(parents=True, exist_ok=True)
            _git(clone.parent, "clone", "--quiet", repo_url, clone.name, timeout=600)
        _git(clone, "fetch", "--quiet", "origin", base)
        path = self.worktree(ticket)
        if path.exists():
            return path  # resuming: keep the work already done
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(clone, "worktree", "add", "--quiet", "-B", branch or branch_for(ticket), str(path), f"origin/{base}")
        name, email = self.identity
        _git(path, "config", "user.name", name)
        _git(path, "config", "user.email", email)
        # Build and test output must never become part of a change, even when the repo forgets to ignore it.
        exclude = Path(_git(path, "rev-parse", "--git-path", "info/exclude").strip())
        exclude = exclude if exclude.is_absolute() else path / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as fh:
            fh.write("\n" + "\n".join(GENERATED) + "\n")
        return path

    def base_checkout(self, repo_url: str, base: str, name: str = "_main") -> Path:
        """A clean worktree of the base branch (Perf compares the branch with it)."""
        clone = self.clone_dir(repo_url)
        path = self.root / "work" / name
        if path.exists():
            _git(path, "checkout", "--quiet", "--detach", f"origin/{base}")
            return path
        _git(clone, "worktree", "add", "--quiet", "--detach", str(path), f"origin/{base}")
        return path

    @staticmethod
    def apply(path: Path, edits: list[Edit], sensitive: list[str], allow_sensitive: bool) -> list[str]:
        """Apply Dev's edits. Refuses paths outside the worktree, inside .git, or on a sensitive path the plan did not
        flag. Returns the changed paths."""
        root = path.resolve()
        changed = []
        for e in edits:
            target = (root / e.path).resolve()
            if root not in target.parents:
                raise WorkspaceError(f"edit outside the worktree: {e.path}")
            rel = target.relative_to(root).as_posix()
            if rel.split("/")[0] == ".git":
                raise WorkspaceError(f"edit outside the worktree (inside .git): {e.path}")
            if not allow_sensitive and any(fnmatch.fnmatch(rel, pat) for pat in sensitive):
                raise WorkspaceError(f"edit to sensitive path {e.path} without a flagged plan")
            if e.action == "delete":
                target.unlink(missing_ok=True)
            elif e.action == "write":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(e.content or "")
            elif e.action == "append":
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("a") as fh:
                    fh.write(e.content or "")
            elif e.action == "replace":
                text = target.read_text()
                if text.count(e.find or "") != 1:
                    raise WorkspaceError(
                        f"replace in {e.path}: the text to find must occur exactly once "
                        f"(found {text.count(e.find or '')} times)"
                    )
                target.write_text(text.replace(e.find, e.content or "", 1))
            changed.append(rel)
        return changed

    @staticmethod
    def diff(path: Path) -> str:
        _git(path, "add", "-A")
        return _git(path, "diff", "--cached", "--stat", "--patch")

    @staticmethod
    def changed_files(path: Path) -> list[str]:
        _git(path, "add", "-A")
        return [f for f in _git(path, "diff", "--cached", "--name-only").splitlines() if f]

    @staticmethod
    def commit(path: Path, message: str) -> str | None:
        _git(path, "add", "-A")
        if not _git(path, "diff", "--cached", "--name-only").strip():
            return None
        _git(path, "commit", "--quiet", "-m", message)
        return _git(path, "rev-parse", "HEAD").strip()

    @staticmethod
    def push(path: Path, ticket: str, branch: str | None = None) -> str:
        branch = branch or branch_for(ticket)
        _git(path, "push", "--quiet", "--force-with-lease", "-u", "origin", f"HEAD:{branch}", timeout=600)
        return branch

    def remove(self, ticket: str, repo_url: str) -> None:
        path = self.worktree(ticket)
        if path.exists():
            _git(self.clone_dir(repo_url), "worktree", "remove", "--force", str(path), check=False)
