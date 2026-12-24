"""Where a ticket's commands run (layer 02). DockerRunner: one sandbox container per ticket with the worktree mounted at
/workspace (no credentials, allowlisted egress; see ../../sandbox). LocalRunner (swf_checks): plain subprocess in the
worktree, for tests and for repos that can't run in the sandbox. Both return the same ExecResult.
"""

from __future__ import annotations

import contextlib
import importlib.util
from pathlib import Path

from swf_checks import runner as checks
from swf_checks.runner import RUN_ENV, ExecResult, Runner  # noqa: F401 - also read from here


def local_env(worktree: Path) -> dict[str, str]:
    from .workspace import WorkspaceError, git_env_for

    env = checks.local_env()
    with contextlib.suppress(WorkspaceError):  # a test's git uses the factory's git dir, never a planted .git
        env = {**env, **git_env_for(worktree), **RUN_ENV}
    return env


class LocalRunner(checks.LocalRunner):
    def __init__(self):
        super().__init__(local_env)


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
