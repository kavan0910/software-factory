"""Where commands run. LocalRunner: a plain subprocess in the worktree, with your rights and few of your variables. A
factory brings its own, which is a sandbox. Both return the same ExecResult."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class ExecResult:
    cmd: str
    exit_code: int
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    def tail(self, n: int = 60) -> str:
        """The end of the output: what goes back to Dev as failing evidence."""
        text = (self.stdout + ("\n" + self.stderr if self.stderr.strip() else "")).strip()
        return "\n".join(text.splitlines()[-n:])


# Agents can edit a file twice within one second without changing its size; Python's bytecode cache keys on
# (mtime in whole seconds, size) and would then run the stale code. Never write bytecode in a ticket's runs.
RUN_ENV = {"PYTHONDONTWRITEBYTECODE": "1"}


# What LocalRunner passes through from the host (SEC-7): enough to find tools and a home, never the host's tokens,
# keys or cloud credentials. The Docker runner passes nothing at all.
PASS_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM", "TZ")


def local_env() -> dict[str, str]:
    return {**{k: os.environ[k] for k in PASS_ENV if k in os.environ}, **RUN_ENV}


class Runner(Protocol):
    def prepare(self, ticket: str, worktree: Path) -> None: ...

    def run(self, ticket: str, cmd: str, timeout_s: float = 900, workdir: str | None = None) -> ExecResult: ...

    def release(self, ticket: str) -> None: ...


class LocalRunner:
    """`env_for` gives the environment for a worktree; without it, `local_env`."""

    def __init__(self, env_for: Callable[[Path], dict[str, str]] | None = None):
        self.paths: dict[str, Path] = {}
        self.env_for = env_for or (lambda worktree: local_env())

    def prepare(self, ticket: str, worktree: Path) -> None:
        self.paths[ticket] = worktree

    def run(self, ticket: str, cmd: str, timeout_s: float = 900, workdir: str | None = None) -> ExecResult:
        cwd = self.paths[ticket] / (workdir or "")
        t0 = time.time()
        try:
            p = subprocess.run(  # not a login shell: a profile could put the host's secrets straight back
                ["bash", "-c", cmd],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=self.env_for(self.paths[ticket]),
            )
            return ExecResult(cmd, p.returncode, p.stdout[-200_000:], p.stderr[-200_000:], round(time.time() - t0, 2))
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            return ExecResult(cmd, 124, out[-200_000:], "timed out", round(time.time() - t0, 2), timed_out=True)

    def release(self, ticket: str) -> None:
        self.paths.pop(ticket, None)
