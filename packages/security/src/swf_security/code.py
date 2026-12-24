"""Throwaway copies of a repo's main branch, for use without a factory: a small clone each, deleted afterwards."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

from swf_base.git import GIT_HARDENING
from swf_records.parts import Repo
from swf_records.replies import Edit


class Clones:
    def __init__(self, repos: Callable[[], Mapping[str, Repo]], folder: Path):
        self.repos, self.folder = repos, Path(folder)

    def throwaway(self, repo: str, key: str) -> Path:
        at, path = self.repos()[repo], self.folder / key
        self.folder.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(path, ignore_errors=True)
        p = subprocess.run(
            ["git", *GIT_HARDENING, "clone", "--quiet", "--depth", "1", "--branch", at.branch, "--", at.url, str(path)],
            capture_output=True,
            text=True,
            timeout=600,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if p.returncode != 0:
            raise RuntimeError(f"could not copy {repo}: {p.stderr.strip()[-300:]}")
        return path

    def edit(self, tree: Path, edits: list[Edit]) -> None:
        root = tree.resolve()
        for e in edits:
            file = (root / e.path).resolve()
            if root not in file.parents or ".git" in file.relative_to(root).parts:
                raise ValueError(f"{e.path} is outside the copy")
            text = file.read_text() if file.is_file() else ""
            if e.action == "delete":
                file.unlink(missing_ok=True)
                continue
            if e.action == "replace":
                if text.count(e.find or "") != 1:
                    raise ValueError(f"replace in {e.path}: the text to find must occur exactly once")
                text = text.replace(e.find, e.content or "", 1)
            else:
                text = (text if e.action == "append" else "") + (e.content or "")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)

    def remove(self, repo: str, key: str) -> None:
        shutil.rmtree(self.folder / key, ignore_errors=True)
