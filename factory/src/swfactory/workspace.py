"""Per-ticket git workspaces (layer 02): one clone per repo, one worktree + branch per ticket.

    ws = Workspace(work_root)
    path = ws.checkout("FACT-1", repo_url, "main")     # worktree on branch factory/fact-1, from origin/main
    ws.apply(path, edits, allowed)                      # Dev's edits, path-checked
    ws.diff(path) · ws.commit(path, msg) · ws.push(path) · ws.remove("FACT-1")

Credentials never enter a worktree: clone/fetch/push run on the host through the git credential helper (gh).
"""

from __future__ import annotations

import fnmatch
import glob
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
    ".factory-handoff/",
    "*.db",
    "*.sqlite",
]


# Paths that need a flagged plan in every repo, whatever its profile says: CI definitions run with the repo's secrets
# as soon as a branch is pushed, before any person has reviewed them (SEC-4).
ALWAYS_SENSITIVE = [".github/**"]


def is_sensitive(rel: str, globs: list[str]) -> bool:
    """Case-insensitive glob match against the profile's sensitive paths plus ALWAYS_SENSITIVE."""
    low = rel.casefold()
    return any(fnmatch.fnmatchcase(low, g.casefold()) for g in [*globs, *ALWAYS_SENSITIVE])


class WorkspaceError(RuntimeError):
    pass


class SensitivePathError(WorkspaceError):
    """An edit to a path the repo profile marks sensitive, on a plan that did not flag it: a plan question, not a
    Dev mistake, so it goes back to the Lead and a person instead of burning rework loops."""

    def __init__(self, paths: list[str]):
        super().__init__(f"edit to sensitive path {', '.join(paths)} without a flagged plan")
        self.paths = paths


def branch_for(ticket: str) -> str:
    return "factory/" + re.sub(r"[^a-z0-9-]+", "-", ticket.lower())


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


def git_env_for(cwd: Path) -> dict[str, str]:
    """Environment for a host command run inside a worktree (hooks, scripts): pins git to the trusted admin dir."""
    env = {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": "/dev/null",
        "GIT_CONFIG_KEY_1": "core.fsmonitor",
        "GIT_CONFIG_VALUE_1": "false",
    }
    work_root = _work_root(cwd)
    if work_root is not None:
        env.update({"GIT_DIR": str(trusted_gitdir(work_root)), "GIT_WORK_TREE": str(work_root)})
    return env


def _git(cwd: Path, *args: str, check: bool = True, timeout: int = 300) -> str:
    cwd = Path(cwd)
    work_root = _work_root(cwd)
    where = []
    if work_root is not None:
        where = ["--git-dir", str(trusted_gitdir(work_root)), "--work-tree", str(work_root)]
    p = subprocess.run(["git", *GIT_HARDENING, *where, *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise WorkspaceError(f"git {' '.join(args)} failed: {p.stderr.strip()[-1500:]}")
    return p.stdout


def _exclude_file(path: Path) -> Path:
    exclude = Path(_git(path, "rev-parse", "--git-path", "info/exclude").strip())
    return exclude if exclude.is_absolute() else path / exclude


def _names(out: str) -> list[str]:
    return [f for f in out.splitlines() if f]


class Workspace:
    def __init__(self, root: str | Path, identity: tuple[str, str] = ("Software Factory", "factory@localhost")):
        self.root = Path(root)
        self.identity = identity

    def clone_dir(self, repo_url: str) -> Path:
        name = repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
        return self.root / "repos" / name

    def worktree(self, ticket: str) -> Path:
        return self.root / "work" / ticket

    def fetched_clone(self, repo_url: str, base: str) -> Path:
        clone = self.clone_dir(repo_url)
        if not (clone / ".git").exists() and not (clone / "HEAD").exists():
            clone.parent.mkdir(parents=True, exist_ok=True)
            _git(clone.parent, "clone", "--quiet", repo_url, clone.name, timeout=600)
        _git(clone, "fetch", "--quiet", "origin", base)
        return clone

    def checkout(
        self, ticket: str, repo_url: str, base: str, branch: str | None = None, start: str | None = None
    ) -> Path:
        """A worktree for the ticket on its branch, from origin/<base> or, for a benchmark replay, a commit SHA."""
        clone = self.fetched_clone(repo_url, base)
        path = self.worktree(ticket)
        if path.exists():
            return path  # resuming: keep the work already done
        if start:
            self.ensure_commit(repo_url, start)
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(
            clone,
            "worktree",
            "add",
            "--quiet",
            "-B",
            branch or branch_for(ticket),
            str(path),
            start or f"origin/{base}",
        )
        name, email = self.identity
        _git(path, "config", "user.name", name)
        _git(path, "config", "user.email", email)
        # Build and test output must never become part of a change, even when the repo forgets to ignore it.
        exclude = _exclude_file(path)
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a") as fh:
            fh.write("\n" + "\n".join(GENERATED) + "\n")
        return path

    def ensure_commit(self, repo_url: str, sha: str) -> Path:
        """Make a commit available in the clone (fetching every branch, then the SHA itself if needed)."""
        clone = self.clone_dir(repo_url)
        if _git(clone, "cat-file", "-t", sha, check=False).strip() == "commit":
            return clone
        _git(clone, "fetch", "--quiet", "origin", "+refs/heads/*:refs/remotes/origin/*", check=False)
        if _git(clone, "cat-file", "-t", sha, check=False).strip() != "commit":
            _git(clone, "fetch", "--quiet", "origin", sha)
        return clone

    def show(self, repo_url: str, sha: str, rel: str) -> str:
        return _git(self.ensure_commit(repo_url, sha), "show", f"{sha}:{rel}")

    def files_between(self, repo_url: str, base: str, head: str) -> list[str]:
        clone = self.ensure_commit(repo_url, base)
        self.ensure_commit(repo_url, head)
        return _names(_git(clone, "diff", "--name-only", base, head))

    @staticmethod
    def shas(path: Path, base: str) -> dict:
        """The commit the branch started from and its head (recorded on the PR, so benchmarks can replay it)."""
        return {
            "base_sha": _git(path, "merge-base", "HEAD", f"origin/{base}").strip(),
            "head_sha": _git(path, "rev-parse", "HEAD").strip(),
        }

    def base_checkout(self, repo_url: str, base: str, name: str = "_main") -> Path:
        """A clean worktree of the base branch as origin has it now (Perf compares with it; missions test on it)."""
        clone = self.fetched_clone(repo_url, base)
        path = self.root / "work" / name
        if path.exists():  # reused: drop anything a sandbox left in it, so it is exactly origin/<base> again
            _git(path, "checkout", "--quiet", "--force", "--detach", f"origin/{base}")
            _git(path, "clean", "-fdq", check=False)
            return path
        _git(clone, "worktree", "add", "--quiet", "--detach", str(path), f"origin/{base}")
        return path

    def detached(self, repo_url: str, sha: str, name: str) -> Path:
        """A worktree detached at one commit (a release on staging is exactly what was merged)."""
        clone = self.ensure_commit(repo_url, sha)
        path = self.root / "work" / name
        if path.exists():
            _git(path, "checkout", "--quiet", "--force", "--detach", sha)
            _git(path, "clean", "-fdq", check=False)
            return path
        _git(clone, "worktree", "add", "--quiet", "--detach", str(path), sha)
        return path

    def is_ancestor(self, repo_url: str, older: str, newer: str) -> bool:
        clone = self.ensure_commit(repo_url, older)
        self.ensure_commit(repo_url, newer)
        p = subprocess.run(
            ["git", *GIT_HARDENING, "merge-base", "--is-ancestor", older, newer], cwd=clone, capture_output=True
        )
        return p.returncode == 0

    def head_of(self, repo_url: str, base: str) -> str:
        return _git(self.fetched_clone(repo_url, base), "rev-parse", f"origin/{base}").strip()

    @staticmethod
    def normalize(path: str) -> str:
        """An agent-supplied path as a clean repo-relative POSIX path, or WorkspaceError (SEC-2).

        Absolute paths, backslashes, empty paths and any `..` component are refused outright rather than resolved, so
        a check on the result (scope, reserved folders, sensitive globs) sees exactly the file that will be written."""
        p = (path or "").strip()
        if not p or "\\" in p or p.startswith("/") or ":" in p.split("/")[0]:
            raise WorkspaceError(f"edit outside the worktree (not a repo-relative path): {path!r}")
        parts = [x for x in p.split("/") if x not in ("", ".")]
        if not parts or ".." in parts:
            raise WorkspaceError(f"edit outside the worktree (not a repo-relative path): {path!r}")
        return "/".join(parts)

    @staticmethod
    def check(
        path: Path,
        edits: list[Edit],
        sensitive: list[str],
        allow_sensitive: bool,
        reserved: dict[str, str] | None = None,
        scope: str | None = None,
    ) -> list[str]:
        """Every rule an edit must pass, for every agent, in one place. Returns the normalised paths.

        Comparisons are case-insensitive: macOS volumes are, so `.FACTORY/x` or `Auth/x` would otherwise slip past a
        check and still land on the protected file."""
        root = Path(path).resolve()
        rels, blocked = [], []
        reserved = {k.strip("/").casefold(): v for k, v in (reserved or {}).items()}
        for e in edits:
            rel = Workspace.normalize(e.path)
            target = (root / rel).resolve()
            if root not in target.parents:
                raise WorkspaceError(f"edit outside the worktree: {e.path}")
            rel = target.relative_to(root).as_posix()  # after symlinks: the file that would really change
            low = rel.casefold()
            if low.split("/")[0] == ".git":
                raise WorkspaceError(f"edit outside the worktree (inside .git): {e.path}")
            for prefix, what in reserved.items():
                if low == prefix or low.startswith(prefix + "/"):
                    raise WorkspaceError(f"{e.path} is under {prefix}/, which is reserved for {what}")
            if scope and not (low == scope.casefold() or low.startswith(scope.strip("/").casefold() + "/")):
                raise WorkspaceError(f"{e.path} is outside {scope}/, the only folder this agent may write")
            if not allow_sensitive and is_sensitive(rel, sensitive):
                blocked.append(rel)
            rels.append(rel)
        if blocked:
            raise SensitivePathError(sorted(set(blocked)))
        return rels

    @staticmethod
    def apply(
        path: Path,
        edits: list[Edit],
        sensitive: list[str],
        allow_sensitive: bool,
        reserved: dict[str, str] | None = None,
        scope: str | None = None,
    ) -> list[str]:
        """Apply an agent's edits. All of them are checked, and every resulting file is computed in memory, before
        anything is written: a refused or impossible change (a replace whose text is not found exactly once) leaves
        the worktree untouched (REL-2). Returns the changed paths."""
        root = Path(path).resolve()
        rels = Workspace.check(root, edits, sensitive, allow_sensitive, reserved, scope)
        pending: dict[str, str | None] = {}
        for e, rel in zip(edits, rels, strict=True):
            target = root / rel
            current = pending[rel] if rel in pending else (target.read_text() if target.is_file() else None)
            if e.action == "delete":
                pending[rel] = None
            elif e.action == "write":
                pending[rel] = e.content or ""
            elif e.action == "append":
                pending[rel] = (current or "") + (e.content or "")
            elif e.action == "replace":
                text = current or ""
                if text.count(e.find or "") != 1:
                    raise WorkspaceError(
                        f"replace in {e.path}: the text to find must occur exactly once "
                        f"(found {text.count(e.find or '')} times)"
                    )
                pending[rel] = text.replace(e.find, e.content or "", 1)
        for rel, content in pending.items():
            target = root / rel
            if content is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
        return rels

    @staticmethod
    def exclude(path: Path, patterns: list[str]) -> None:
        """Keep these paths out of every commit from this worktree (added to its info/exclude)."""
        exclude = _exclude_file(path)
        have = exclude.read_text().splitlines() if exclude.exists() else []
        new = [p for p in patterns if p not in have]
        if new:
            with exclude.open("a") as fh:
                fh.write("\n" + "\n".join(new) + "\n")

    @staticmethod
    def diff(path: Path) -> str:
        _git(path, "add", "-A")
        return _git(path, "diff", "--cached", "--stat", "--patch")

    @staticmethod
    def diff_from(path: Path, base: str, *, staged: bool = False) -> str:
        """Everything the branch changed since `base`, committed or not (`diff`: only what is not committed).
        `staged`: the caller has just looked at the tree and nothing has written to it since."""
        if not staged:
            _git(path, "add", "-A")
        return _git(path, "diff", "--cached", "--patch", base)

    @staticmethod
    def changed_from(path: Path, base: str) -> list[str]:
        _git(path, "add", "-A")
        return _names(_git(path, "diff", "--cached", "--name-only", base))

    @staticmethod
    def changed_files(path: Path) -> list[str]:
        _git(path, "add", "-A")
        return _names(_git(path, "diff", "--cached", "--name-only"))

    @staticmethod
    def snapshot(path: Path, base: str) -> tuple[str, list[str], str]:
        """(diff, changed_files, diff_from base) of one moment: the tree is staged once, not once for each."""
        diff = Workspace.diff(path)
        changed = _names(_git(path, "diff", "--cached", "--name-only"))
        return diff, changed, Workspace.diff_from(path, base, staged=True)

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
