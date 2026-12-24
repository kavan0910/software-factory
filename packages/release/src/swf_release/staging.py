"""Where a release runs: a container on this computer with no way out, or a process. Never production."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import httpx
from swf_records.parts import Live, StagingError
from swf_records.releases import ReleaseProfile

from .canary import run_canary


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_healthy(url: str, timeout_s: float = 60, gone=lambda: False) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end and not gone():
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


class _Canary:
    def canary(
        self, inst: Live, prof: ReleaseProfile, journeys: int, tag: str = "", budget: float | None = None
    ) -> dict:
        return run_canary(inst.url, prof, journeys, tag=tag, budget=budget)


class LocalStaging(_Canary):
    """A release as a local process (repos with `release.start`). Logs go to a file next to the checkout."""

    kind = "local"

    def start(
        self, rid: int, path: Path, prof: ReleaseProfile, env: dict[str, str] | None = None
    ) -> Live:
        if not prof.start:
            raise StagingError("the repo profile's release has no `start` command for local staging")
        port = free_port()
        log = path.parent / f"release-{rid}.log"
        fh = log.open("w")
        p = subprocess.Popen(
            prof.start.replace("{port}", str(port)),
            shell=True,
            cwd=path,
            env={**os.environ, **(env or {})},
            stdout=fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        inst = Live(str(p.pid), port, str(log))
        if not wait_healthy(inst.url + prof.health, 30, gone=lambda: p.poll() is not None):
            self.stop(inst)
            raise StagingError(f"release {rid} did not become healthy: {self.logs(inst)[-800:]}")
        return inst

    @staticmethod
    def _reap(pid: int) -> bool:
        """True when the process has exited (reaping it if it is our child, so it doesn't linger as a zombie)."""
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
            return done == pid
        except ChildProcessError:  # not our child (a runner restart): ask the OS
            try:
                os.kill(pid, 0)
                return False
            except (ProcessLookupError, PermissionError):
                return True

    def stop(self, inst: Live) -> None:
        try:
            pid = int(inst.ref)
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, ValueError, PermissionError):
            return
        end = time.monotonic() + 5
        while time.monotonic() < end and not self._reap(pid):
            time.sleep(0.05)

    def alive(self, inst: Live) -> bool:
        try:
            return not self._reap(int(inst.ref))
        except ValueError:
            return False

    def logs(self, inst: Live, n: int = 60) -> str:
        p = Path(inst.logs) if inst.logs else None
        return "\n".join(p.read_text(errors="replace").splitlines()[-n:]) if p and p.exists() else ""


STAGING_NET = "factory-staging-net"  # --internal: a release has no route out
FORWARDER_IMAGE = "python:3.12-alpine"  # only python3 is used
FORWARDER = """
import asyncio
async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data); await w.drain()
    finally:
        w.close()
async def handle(cr, cw):
    try:
        ur, uw = await asyncio.open_connection("{target}", {port})
    except OSError:
        cw.close(); return
    await asyncio.gather(pipe(cr, uw), pipe(ur, cw), return_exceptions=True)
async def main():
    server = await asyncio.start_server(handle, "0.0.0.0", 8080)
    async with server:
        await server.serve_forever()
asyncio.run(main())
"""


class DockerStaging(_Canary):
    """A release as a container from an image built from the release's checkout, on 127.0.0.1 only, read-only,
    no capabilities, 1 CPU / 1 GB."""

    kind = "docker"

    def __init__(self, ns: str = "", home: Path | None = None, forwarder: str = FORWARDER_IMAGE):
        # Release ids restart at 1 in every instance's state DB, so container and image names carry the instance:
        # without it, a demo instance's deploy removed another instance's live staging container of the same id.
        self.ns, self.home, self.forwarder = ns, home, forwarder

    def _name(self, rid: int) -> str:
        return f"{self.ns}-{rid}" if self.ns else str(rid)

    def _sh(self, *args: str, timeout: int = 1200, check: bool = True) -> subprocess.CompletedProcess:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if check and p.returncode != 0:
            raise StagingError(f"{' '.join(args[:3])} failed: {(p.stderr or p.stdout)[-800:]}")
        return p

    def start(
        self, rid: int, path: Path, prof: ReleaseProfile, env: dict[str, str] | None = None
    ) -> Live:
        d = prof.docker
        if d is None:
            raise StagingError("the repo profile's release has no `docker` section for docker staging")
        ours = d.dockerfile.startswith("factory:")
        if ours and self.home is None:
            raise StagingError(f"{d.dockerfile} is kept in a factory, and there is none here: name one in the repo")
        dockerfile = self.home / d.dockerfile[8:] if ours else path / d.dockerfile
        tag = f"factory-release:{self._name(rid)}"
        self._sh("docker", "build", "-q", "-t", tag, "-f", str(dockerfile), str(path / d.context))
        name, port = f"factory-release-{self._name(rid)}", free_port()
        self._sh("docker", "rm", "-f", name, f"{name}-fwd", check=False)
        # The release runs on an internal network with no route out (it can't call home or fetch anything); a small
        # forwarder on both networks carries only the canary's inbound connections to it.
        self._ensure_network()
        self._sh(
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--network",
            STAGING_NET,
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--cpus",
            "1",
            "--memory",
            "1g",
            "--pids-limit",
            "512",
            *(x for k, v in (env or {}).items() for x in ("-e", f"{k}={v}")),
            tag,
        )
        inst = Live(name, port)
        try:
            self._forwarder(name, port, d.port)
        except StagingError:
            self.stop(inst)
            raise
        if not wait_healthy(inst.url + prof.health, 90):
            logs = self.logs(inst)
            self.stop(inst)
            raise StagingError(f"release {rid} did not become healthy: {logs[-800:]}")
        return inst

    def _ensure_network(self) -> None:
        if self._sh("docker", "network", "inspect", STAGING_NET, check=False, timeout=30).returncode != 0:
            self._sh("docker", "network", "create", "--internal", "--label", "factory=1", STAGING_NET, check=False)

    def _forwarder(self, name: str, port: int, app_port: int) -> None:
        self._sh(
            "docker", "run", "-d", "--name", f"{name}-fwd", "-p", f"127.0.0.1:{port}:8080",
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", "1000:1000",
            "--cpus", "0.5", "--memory", "128m", "--pids-limit", "64",
            self.forwarder, "python3", "-c", FORWARDER.replace("{target}", name).replace("{port}", str(app_port)),
        )  # fmt: skip
        self._sh("docker", "network", "connect", STAGING_NET, f"{name}-fwd")

    def stop(self, inst: Live) -> None:
        self._sh("docker", "rm", "-f", inst.ref, f"{inst.ref}-fwd", check=False, timeout=60)
        self._sh(
            "docker", "image", "rm", "-f", f"factory-release:{inst.ref.removeprefix('factory-release-')}", check=False
        )

    def alive(self, inst: Live) -> bool:
        p = self._sh("docker", "inspect", "-f", "{{.State.Running}}", inst.ref, check=False, timeout=30)
        return p.stdout.strip() == "true"

    def logs(self, inst: Live, n: int = 60) -> str:
        p = self._sh("docker", "logs", "--tail", str(n), inst.ref, check=False, timeout=30)
        return (p.stdout + p.stderr)[-6000:]
