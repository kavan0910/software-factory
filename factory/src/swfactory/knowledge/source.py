"""One commit (or tree) of a repo, read through git objects only.

No checkout, so a symlink, a hook or a filter in a hostile repo has nothing to act on. Everything is bounded, and what
a limit left out is in `notes`, because a file nobody read is not the same as a file with nothing in it.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from swf_base.git import GIT_HARDENING, WorkspaceError, _work_root, trusted_gitdir

FETCH_TIMEOUT_S = 60
MAX_FILES = 20_000
MAX_FILE_BYTES = 400_000
MAX_TOTAL_BYTES = 24_000_000
REGULAR = (b"100644", b"100755")  # not a symlink (120000) and not a submodule (160000)


def git(cwd: Path, *args: str, data: bytes | None = None, env: dict | None = None, timeout: float = 120) -> bytes:
    """Like workspace._git (same hardening, same trusted git dir), but in bytes: a repo may hold any encoding."""
    root = _work_root(cwd)
    where = ["--git-dir", str(trusted_gitdir(root)), "--work-tree", str(root)] if root is not None else []
    p = subprocess.run(
        ["git", *GIT_HARDENING, *where, *args],
        cwd=cwd,
        input=data,
        capture_output=True,
        timeout=timeout,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
    )
    if p.returncode != 0:
        raise WorkspaceError(f"git {args[0]} failed: {p.stderr.decode(errors='replace').strip()[-500:]}")
    return p.stdout


def fetch(store: Path, url: str, branch: str) -> str:
    """The newest commit of a branch, in a small bare store of its own; returns its id. Not the line's clone, so the
    map never waits for, or gets in the way of, a ticket."""
    fresh = not (store / "HEAD").exists()
    store.mkdir(parents=True, exist_ok=True)
    try:
        if fresh:
            git(store, "init", "--quiet", "--bare")
        git(store, "fetch", "--quiet", "--no-tags", "--depth", "1", "--", url, branch, timeout=FETCH_TIMEOUT_S)
    except BaseException:
        if fresh:
            shutil.rmtree(store, ignore_errors=True)
        raise
    return git(store, "rev-parse", "FETCH_HEAD").decode().strip()


class Source:
    def __init__(self, cwd: Path, treeish: str):
        self.cwd, self.notes = Path(cwd), []
        self._blobs: dict[str, tuple[bytes, int]] = {}
        self.unread: list[str] = []  # files that were asked for and left out
        self._spent = 0
        for entry in git(self.cwd, "ls-tree", "-r", "-l", "-z", treeish).split(b"\0"):
            meta, tab, name = entry.partition(b"\t")
            if not tab:
                continue
            mode, _, oid, size = meta.split()
            if mode not in REGULAR:
                continue
            if len(self._blobs) >= MAX_FILES:
                self.notes.append(f"only the first {MAX_FILES} files were listed")
                break
            self._blobs[name.decode(errors="replace")] = (oid, int(size))
        self.files = list(self._blobs)

    def __contains__(self, path: str) -> bool:
        return path in self._blobs

    def read(self, paths: list[str], limit: int = MAX_FILE_BYTES) -> dict[str, str]:
        """{path: text} for the files that fit. The others are counted in `notes`."""
        want, left = [], len(self.unread)
        for p in dict.fromkeys(paths):
            oid, size = self._blobs.get(p, (b"", 0))
            if not oid:
                continue
            if size > limit or self._spent + size > MAX_TOTAL_BYTES:
                self.unread.append(p)
                continue
            self._spent += size
            want.append((p, oid))
        if len(self.unread) > left:
            self.notes.append(f"{len(self.unread) - left} files were too large to read")
        if not want:
            return {}
        out = git(self.cwd, "cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid in want))
        found, at = {}, 0
        for p, _ in want:
            end = out.index(b"\n", at)
            head = out[at:end].split()
            if len(head) != 3:  # "<oid> missing": a damaged store
                raise WorkspaceError(f"git has no content for {p}")
            size = int(head[2])
            found[p] = out[end + 1 : end + 1 + size].decode(errors="replace")
            at = end + 1 + size + 1
        return found


def export(cwd: Path, treeish: str, dest: Path) -> None:
    """Write a tree's files into `dest`, a new folder. Through a throwaway index, so the ticket's own is untouched
    (and unlike `git archive`, no .gitattributes line can leave a file out)."""
    dest.mkdir(parents=True)
    root = _work_root(cwd)
    gitdir = str(trusted_gitdir(root)) if root is not None else str(cwd)
    index = dest.parent / f".{dest.name}.index"
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}
    try:
        for args in (["read-tree", treeish], ["checkout-index", "--all", "--quiet"]):
            cmd = ["git", *GIT_HARDENING, "--git-dir", gitdir, "--work-tree", str(dest), *args]
            p = subprocess.run(cmd, cwd=dest, capture_output=True, env=env, timeout=300)
            if p.returncode != 0:
                raise WorkspaceError(f"git {args[0]} failed: {p.stderr.decode(errors='replace').strip()[-500:]}")
    finally:
        index.unlink(missing_ok=True)
