#!/usr/bin/env python3
"""Per-ticket Docker sandboxes for the Software Factory.

Agents reason on the host; every command they run goes through `exec()` into a
container that holds no credentials and can only reach the hosts listed in
proxy/allowlist.txt (via an allowlisting squid proxy on an --internal network).

Standard library only; shells out to the `docker` CLI.

Library use:
    import sandbox
    name = sandbox.start("TICKET-42", "/path/to/worktree")
    r = sandbox.exec(name, "uv run pytest -q", timeout_s=900)
    sandbox.stop(name)

CLI:
    python sandbox.py build|up|start|exec|stop|cleanup|reload|ls|selftest
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROXY_DIR = HERE / "proxy"
ALLOWLIST = PROXY_DIR / "allowlist.txt"

VERSION = os.environ.get("FACTORY_SANDBOX_VERSION", "0.1.0")
IMAGE = f"factory-sandbox:{VERSION}"
PROXY_IMAGE = f"factory-egress-proxy:{VERSION}"

SANDBOX_NET = "factory-sandbox-net"  # --internal: no route to the internet
EGRESS_NET = "factory-egress-net"  # normal bridge; only the proxy is attached
PROXY_NAME = "factory-egress-proxy"
PROXY_ALIAS = "egress-proxy"
PROXY_PORT = 3128

LABEL = "factory.sandbox"  # every container/network we create carries factory.sandbox=1
ROLE = "factory.role"  # sandbox | proxy | network
TICKET = "factory.ticket"
NAME_PREFIX = "factory-sbx-"

AGENT_UID = 1000
DEFAULT_MAX_OUTPUT = 256 * 1024  # bytes kept per stream in exec() results

PROXY_URL = f"http://{PROXY_ALIAS}:{PROXY_PORT}"
NO_PROXY = "localhost,127.0.0.1,::1"
SANDBOX_ENV = {
    "HTTP_PROXY": PROXY_URL,
    "HTTPS_PROXY": PROXY_URL,
    "http_proxy": PROXY_URL,
    "https_proxy": PROXY_URL,
    "NO_PROXY": NO_PROXY,
    "no_proxy": NO_PROXY,
    "NODE_USE_ENV_PROXY": "1",  # Node >=22.21 built-in fetch honours *_PROXY
    "npm_config_proxy": PROXY_URL,
    "npm_config_https_proxy": PROXY_URL,
    # The root filesystem is read-only. Tools installed in the image stay in /opt/uv-tools (their launchers point
    # there), but `uvx` creates tool environments at run time, so they go to the writable home tmpfs.
    "UV_TOOL_DIR": "/home/agent/.local/share/uv/tools",
}


class SandboxError(RuntimeError):
    pass


# --------------------------------------------------------------------------- docker helpers


def _docker(*args: str, check: bool = True, timeout: float | None = 120) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL
    )
    if check and proc.returncode != 0:
        raise SandboxError(f"docker {' '.join(args[:3])} failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc


def _inspect(kind: str, name: str) -> dict | None:
    proc = _docker(kind, "inspect", name, check=False)
    if proc.returncode != 0:
        return None
    data = json.loads(proc.stdout)
    return data[0] if data else None


def _image_exists(image: str) -> bool:
    return _docker("image", "inspect", image, check=False).returncode == 0


def _is_factory_container(info: dict | None, role: str | None = None) -> bool:
    if not info:
        return False
    labels = info.get("Config", {}).get("Labels") or {}
    return labels.get(LABEL) == "1" and (role is None or labels.get(ROLE) == role)


def _sanitize(ticket_id: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_.-]+", "-", ticket_id).strip("-.").lower()
    if not s:
        raise SandboxError(f"invalid ticket id: {ticket_id!r}")
    return s[:60]


def container_name(ticket_id: str) -> str:
    return NAME_PREFIX + _sanitize(ticket_id)


# --------------------------------------------------------------------------- build / infra


def build(no_cache: bool = False, quiet: bool = False) -> None:
    """Build the sandbox image and the proxy image."""
    for tag, ctx in ((PROXY_IMAGE, PROXY_DIR), (IMAGE, HERE)):
        cmd = ["docker", "build", "-t", tag, "--label", f"{LABEL}=1"]
        if no_cache:
            cmd.append("--no-cache")
        if quiet:
            cmd.append("-q")
        cmd.append(str(ctx))
        print(f"+ {' '.join(cmd)}", file=sys.stderr)
        if subprocess.run(cmd).returncode != 0:
            raise SandboxError(f"build of {tag} failed")


def ensure_network() -> None:
    """Create the internal sandbox network and the proxy's egress network (idempotent)."""
    for net, internal in ((SANDBOX_NET, True), (EGRESS_NET, False)):
        info = _inspect("network", net)
        if info is None:
            args = ["network", "create", "--driver", "bridge", "--label", f"{LABEL}=1", "--label", f"{ROLE}=network"]
            if internal:
                args.append("--internal")
            _docker(*args, net)
            info = _inspect("network", net)
        if bool(info.get("Internal")) != internal:
            raise SandboxError(f"network {net} exists with Internal={info.get('Internal')}; expected {internal}. "
                               f"Remove it (python sandbox.py cleanup --all) and retry.")


def ensure_proxy(timeout_s: float = 30) -> str:
    """Start the allowlisting egress proxy if it is not running. Returns its container name."""
    ensure_network()
    info = _inspect("container", PROXY_NAME)
    if info and info["State"]["Running"] and SANDBOX_NET in info["NetworkSettings"]["Networks"]:
        return PROXY_NAME
    if info:
        if not _is_factory_container(info, "proxy"):
            raise SandboxError(f"a non-factory container named {PROXY_NAME} exists; refusing to touch it")
        _docker("rm", "-f", PROXY_NAME)
    if not _image_exists(PROXY_IMAGE):
        _docker("build", "-t", PROXY_IMAGE, "--label", f"{LABEL}=1", str(PROXY_DIR), timeout=600)
    _docker(
        "run", "-d", "--name", PROXY_NAME,
        "--label", f"{LABEL}=1", "--label", f"{ROLE}=proxy",
        "--network", EGRESS_NET,
        "--read-only", "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m,mode=1777",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--pids-limit", "256", "--memory", "256m", "--cpus", "0.5",
        "--restart", "unless-stopped",
        "--mount", f"type=bind,src={PROXY_DIR},dst=/etc/squid/factory,readonly",
        PROXY_IMAGE,
    )
    _docker("network", "connect", "--alias", PROXY_ALIAS, SANDBOX_NET, PROXY_NAME)
    _wait_proxy(timeout_s)
    return PROXY_NAME


def _wait_proxy(timeout_s: float = 30) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        probe = _docker("exec", PROXY_NAME, "nc", "-z", "127.0.0.1", str(PROXY_PORT), check=False)
        if probe.returncode == 0:
            return
        time.sleep(0.5)
    logs = _docker("logs", "--tail", "30", PROXY_NAME, check=False)
    raise SandboxError(f"proxy did not become ready:\n{logs.stdout}{logs.stderr}")


def reload_allowlist() -> None:
    """Re-read proxy/allowlist.txt in the running proxy (no restart of sandboxes needed)."""
    ensure_proxy()
    _docker("exec", PROXY_NAME, "squid", "-k", "parse", "-f", "/etc/squid/factory/squid.conf")  # validate first
    _docker("exec", PROXY_NAME, "squid", "-k", "reconfigure", "-f", "/etc/squid/factory/squid.conf")
    time.sleep(0.5)
    _wait_proxy()


def allowlist() -> list[str]:
    return [ln.strip() for ln in ALLOWLIST.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


# --------------------------------------------------------------------------- sandbox lifecycle


def start(ticket_id: str, worktree_path: str | os.PathLike, cpus: float = 2, memory: str = "4g",
          pids_limit: int = 512, tmp_size: str = "1g", home_size: str = "2g") -> str:
    """Start (or reuse) the sandbox for a ticket. Returns the container name."""
    wt = Path(worktree_path).expanduser().resolve()
    if not wt.is_dir():
        raise SandboxError(f"worktree does not exist: {wt}")
    if wt == Path("/") or wt == Path.home():
        raise SandboxError(f"refusing to mount {wt} as a worktree")
    if not _image_exists(IMAGE):
        raise SandboxError(f"image {IMAGE} not found; run `python sandbox.py build`")
    ensure_proxy()

    name = container_name(ticket_id)
    info = _inspect("container", name)
    if info:
        if not _is_factory_container(info, "sandbox"):
            raise SandboxError(f"a non-factory container named {name} exists; refusing to touch it")
        mounts = {m["Destination"]: m["Source"] for m in info.get("Mounts", [])}
        git_ok = not (wt / ".git").is_file() or "/workspace/.git" in mounts  # an older container lacks the guard
        if info["State"]["Running"] and mounts.get("/workspace") == str(wt) and git_ok:
            return name
        _docker("rm", "-f", name)

    args = [
        "run", "-d", "--name", name, "--hostname", name[:63],
        "--label", f"{LABEL}=1", "--label", f"{ROLE}=sandbox", "--label", f"{TICKET}={ticket_id}",
        "--network", SANDBOX_NET,
        "--user", f"{AGENT_UID}:{AGENT_UID}",
        "--read-only",
        "--tmpfs", f"/tmp:rw,exec,nosuid,nodev,size={tmp_size},mode=1777",
        "--tmpfs", "/var/tmp:rw,nosuid,nodev,size=256m,mode=1777",
        "--tmpfs", f"/home/agent:rw,exec,nosuid,nodev,size={home_size},uid={AGENT_UID},gid={AGENT_UID},mode=0755",
        "--shm-size", "512m",
        "--cpus", str(cpus), "--memory", memory, "--memory-swap", memory,
        "--pids-limit", str(pids_limit),
        "--ulimit", "nofile=8192:8192",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--init",
        "--mount", f"type=bind,src={wt},dst=/workspace",
        "--workdir", "/workspace",
    ]
    if (wt / ".git").is_file():
        # A linked worktree's .git file tells host git where the repository is. Mounted read-only over itself, code in
        # the sandbox can neither rewrite nor replace it, so it can't point host git at a config it controls (SEC-1).
        # (Git can't use it inside the sandbox anyway: it names a host path that is not mounted.)
        args += ["--mount", f"type=bind,src={wt / '.git'},dst=/workspace/.git,readonly"]
    for k, v in SANDBOX_ENV.items():  # the ONLY env passed; nothing from the host
        args += ["--env", f"{k}={v}"]
    args += [IMAGE, "sleep", "infinity"]
    for attempt in range(4):
        try:
            _docker(*args)
            return name
        except SandboxError as e:
            # Docker Desktop's file sharing can briefly report a just-recreated host folder as missing; retry.
            if "bind source path does not exist" not in str(e) or attempt == 3:
                raise
            _docker("rm", "-f", name, check=False)
            time.sleep(2 * (attempt + 1))
    return name


def _read_capped(f, size: int, cap: int) -> tuple[str, bool]:
    f.seek(0)
    if size <= cap:
        return f.read().decode("utf-8", "replace"), False
    head_n, tail_n = cap * 3 // 4, cap // 4
    head = f.read(head_n)
    f.seek(size - tail_n)
    tail = f.read()
    marker = f"\n\n... [truncated: {size - head_n - tail_n} of {size} bytes omitted] ...\n\n"
    return head.decode("utf-8", "replace") + marker + tail.decode("utf-8", "replace"), True


def exec(container: str, cmd: str | list[str], timeout_s: float = 600, workdir: str = "/workspace",
         env: dict[str, str] | None = None, max_output: int = DEFAULT_MAX_OUTPUT) -> dict:
    """Run a command in a sandbox. A string runs under `bash -c`; a list runs as argv.

    Returns {exit_code, stdout, stderr, duration_s, timed_out, stdout_bytes, stderr_bytes,
    stdout_truncated, stderr_truncated}. On timeout exit_code is 124 (137 if it had to be killed).
    `env` is for non-secret settings only.
    """
    argv = ["bash", "-c", cmd] if isinstance(cmd, str) else list(cmd)
    t = max(1, int(round(timeout_s)))
    docker_cmd = ["docker", "exec", "-w", workdir]
    for k, v in (env or {}).items():
        docker_cmd += ["-e", f"{k}={v}"]
    docker_cmd += [container, "timeout", "--kill-after=5", f"{t}s", *argv]

    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        t0 = time.monotonic()
        proc = subprocess.Popen(docker_cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
        host_timeout = False
        try:
            code = proc.wait(timeout=t + 30)
        except subprocess.TimeoutExpired:
            proc.kill()
            code = proc.wait()
            host_timeout = True
        duration = time.monotonic() - t0
        out_size, err_size = out.seek(0, 2), err.seek(0, 2)
        stdout, out_trunc = _read_capped(out, out_size, max_output)
        stderr, err_trunc = _read_capped(err, err_size, max_output)
    timed_out = host_timeout or code in (124, 137) and duration >= t - 0.5
    return {
        "exit_code": 124 if host_timeout else code,
        "stdout": stdout,
        "stderr": stderr,
        "duration_s": round(duration, 3),
        "timed_out": timed_out,
        "stdout_bytes": out_size,
        "stderr_bytes": err_size,
        "stdout_truncated": out_trunc,
        "stderr_truncated": err_trunc,
    }


def stop(container: str) -> bool:
    """Remove one factory sandbox. Refuses to touch containers we did not create."""
    info = _inspect("container", container)
    if info is None:
        return False
    if not _is_factory_container(info, "sandbox"):
        raise SandboxError(f"{container} is not a factory sandbox; refusing to remove it")
    _docker("rm", "-f", container)
    return True


def list_sandboxes() -> list[dict]:
    proc = _docker("ps", "-a", "--filter", f"label={LABEL}=1", "--filter", f"label={ROLE}=sandbox",
                   "--format", "{{json .}}")
    rows = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    return [{"name": r["Names"], "state": r["State"], "status": r["Status"],
             "ticket": dict(kv.split("=", 1) for kv in r["Labels"].split(",") if "=" in kv).get(TICKET)}
            for r in rows]


def cleanup_all(include_infra: bool = False) -> list[str]:
    """Remove every factory sandbox container (label filter). With include_infra, also the
    proxy and the factory networks. Never touches unlabelled containers."""
    removed = []
    roles = ["sandbox"] + (["proxy"] if include_infra else [])
    for role in roles:
        proc = _docker("ps", "-aq", "--filter", f"label={LABEL}=1", "--filter", f"label={ROLE}={role}")
        ids = proc.stdout.split()
        for cid in ids:
            info = _inspect("container", cid)
            if _is_factory_container(info, role):  # double-check before removal
                _docker("rm", "-f", cid)
                removed.append(info["Name"].lstrip("/"))
    if include_infra:
        proc = _docker("network", "ls", "-q", "--filter", f"label={LABEL}=1")
        for nid in proc.stdout.split():
            info = _inspect("network", nid)
            if info and (info.get("Labels") or {}).get(LABEL) == "1":
                _docker("network", "rm", nid, check=False)
                removed.append(info["Name"])
    return removed


# --------------------------------------------------------------------------- CLI


def _cli(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="sandbox.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build sandbox + proxy images")
    b.add_argument("--no-cache", action="store_true")
    sub.add_parser("up", help="create networks and start the egress proxy")
    s = sub.add_parser("start", help="start a sandbox for a ticket")
    s.add_argument("ticket_id")
    s.add_argument("worktree")
    s.add_argument("--cpus", type=float, default=2)
    s.add_argument("--memory", default="4g")
    e = sub.add_parser("exec", help="run a command: exec CONTAINER -- CMD...")
    e.add_argument("container")
    e.add_argument("command", nargs=argparse.REMAINDER)
    e.add_argument("--timeout", type=float, default=600)
    e.add_argument("--workdir", default="/workspace")
    e.add_argument("--json", action="store_true", help="print the full result dict as JSON")
    st = sub.add_parser("stop", help="remove a sandbox")
    st.add_argument("container")
    c = sub.add_parser("cleanup", help="remove all factory sandboxes")
    c.add_argument("--all", action="store_true", help="also remove the proxy and factory networks")
    sub.add_parser("reload", help="reload proxy/allowlist.txt in the running proxy")
    sub.add_parser("ls", help="list factory sandboxes")
    sub.add_parser("allowlist", help="print the effective allowlist")
    sub.add_parser("selftest", help="run the security/tooling self-test against the real image")
    a = p.parse_args(argv)

    if a.cmd == "build":
        build(no_cache=a.no_cache)
        size = _docker("image", "inspect", IMAGE, "--format", "{{.Size}}").stdout.strip()
        print(f"{IMAGE}: {int(size) / 1e9:.2f} GB")
    elif a.cmd == "up":
        print(ensure_proxy())
    elif a.cmd == "start":
        print(start(a.ticket_id, a.worktree, cpus=a.cpus, memory=a.memory))
    elif a.cmd == "exec":
        cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not cmd:
            p.error("exec needs a command")
        r = exec(a.container, cmd[0] if len(cmd) == 1 else shlex.join(cmd), timeout_s=a.timeout,
                 workdir=a.workdir)
        if a.json:
            print(json.dumps(r, indent=2))
        else:
            sys.stdout.write(r["stdout"])
            sys.stderr.write(r["stderr"])
            if r["timed_out"]:
                print(f"[timed out after {a.timeout}s]", file=sys.stderr)
        return r["exit_code"]
    elif a.cmd == "stop":
        print("removed" if stop(a.container) else "not found")
    elif a.cmd == "cleanup":
        for n in cleanup_all(include_infra=a.all):
            print(f"removed {n}")
    elif a.cmd == "reload":
        reload_allowlist()
        print("allowlist reloaded:", ", ".join(allowlist()))
    elif a.cmd == "ls":
        for r in list_sandboxes():
            print(f"{r['name']:40} {r['state']:10} ticket={r['ticket']}")
    elif a.cmd == "allowlist":
        print("\n".join(allowlist()))
    elif a.cmd == "selftest":
        sys.path.insert(0, str(HERE))
        import test_sandbox

        return test_sandbox.run_selftest()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_cli())
    except SandboxError as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)
