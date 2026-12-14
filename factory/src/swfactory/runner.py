"""Where commands run (layer 02). DockerRunner: one sandbox container per ticket with the worktree mounted at
/workspace (no credentials, allowlisted egress; see ../../sandbox). LocalRunner: plain subprocess in the worktree,
for tests and for repos that can't run in the sandbox. Both return the same ExecResult.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import subprocess
import time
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


def local_env(worktree: Path | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
    if worktree is not None:
        from .workspace import WorkspaceError, git_env_for

        with contextlib.suppress(WorkspaceError):  # a test's git uses the factory's git dir, never a planted .git
            env.update(git_env_for(worktree))
    return {**env, **RUN_ENV}


class Runner(Protocol):
    def prepare(self, ticket: str, worktree: Path) -> None: ...

    def run(self, ticket: str, cmd: str, timeout_s: float = 900, workdir: str | None = None) -> ExecResult: ...

    def release(self, ticket: str) -> None: ...


class LocalRunner:
    def __init__(self):
        self.paths: dict[str, Path] = {}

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
                env=local_env(self.paths[ticket]),
            )
            return ExecResult(cmd, p.returncode, p.stdout[-200_000:], p.stderr[-200_000:], round(time.time() - t0, 2))
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            return ExecResult(cmd, 124, out[-200_000:], "timed out", round(time.time() - t0, 2), timed_out=True)

    def release(self, ticket: str) -> None:
        self.paths.pop(ticket, None)


def _load_sandbox(path: Path):
    spec = importlib.util.spec_from_file_location("factory_sandbox", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DockerRunner:
    def __init__(self, sandbox_py: Path, cpus: float = 2, memory: str = "4g"):
        self.sandbox_py = sandbox_py
        self.cpus, self.memory = cpus, memory
        self.containers: dict[str, str] = {}
        self._sb = None

    @property
    def sb(self):
        """The sandbox module, loaded on first use (Phase 1 work never needs Docker)."""
        if self._sb is None:
            self._sb = _load_sandbox(self.sandbox_py)
        return self._sb

    def prepare(self, ticket: str, worktree: Path) -> None:
        if ticket not in self.containers:
            self.containers[ticket] = self.sb.start(ticket, worktree, cpus=self.cpus, memory=self.memory)

    def run(self, ticket: str, cmd: str, timeout_s: float = 900, workdir: str | None = None) -> ExecResult:
        wd = "/workspace" + (f"/{workdir}" if workdir else "")
        env = " ".join(f"{k}={v}" for k, v in RUN_ENV.items())
        r = self.sb.exec(
            self.containers[ticket], ["bash", "-lc", f"export {env}; {cmd}"], timeout_s=timeout_s, workdir=wd
        )
        return ExecResult(cmd, r["exit_code"], r["stdout"], r["stderr"], r["duration_s"], r.get("timed_out", False))

    def release(self, ticket: str) -> None:
        name = self.containers.pop(ticket, None)
        if name:
            self.sb.stop(name)
