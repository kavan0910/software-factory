"""Self-test for the factory sandbox, against the REAL image and proxy.

    pytest -q factory/sandbox/test_sandbox.py      # needs pytest
    python factory/sandbox/sandbox.py selftest     # stdlib-only runner, same checks

Requires Docker and a built image (`python sandbox.py build`).
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import os
import tempfile
import time
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox as sb  # noqa: E402

CPUS = 2
MEMORY = "2g"
MEMORY_BYTES = 2 * 1024**3
PIDS = 512

SECRET_NAME = re.compile(r"TOKEN|SECRET|PASSW|API_?KEY|ACCESS_?KEY|PRIVATE|CREDENTIAL|AUTH|SESSION|COOKIE|_KEY\b", re.I)
SECRET_VALUE = re.compile(
    r"sk-ant-|sk-[A-Za-z0-9]{20,}|ghp_|gho_|ghs_|github_pat_|xox[abpr]-|AKIA[0-9A-Z]{16}|fc-[0-9a-f]{20,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY", re.I)


class Ctx:
    def __init__(self) -> None:
        self.ticket = f"selftest-{uuid.uuid4().hex[:8]}"
        self.worktree = Path(tempfile.mkdtemp(prefix="factory-sbx-selftest-"))
        (self.worktree / "README.md").write_text("selftest worktree\n")
        self.name = sb.start(self.ticket, self.worktree, cpus=CPUS, memory=MEMORY, pids_limit=PIDS)

    def sh(self, cmd: str, timeout: float = 120, **kw) -> dict:
        return sb.exec(self.name, cmd, timeout_s=timeout, **kw)

    def ok(self, cmd: str, timeout: float = 120) -> str:
        r = self.sh(cmd, timeout)
        assert r["exit_code"] == 0, f"`{cmd}` exit={r['exit_code']}\nstdout={r['stdout'][-2000:]}\nstderr={r['stderr'][-2000:]}"
        return r["stdout"].strip()

    def close(self) -> None:
        try:
            sb.stop(self.name)
        finally:
            shutil.rmtree(self.worktree, ignore_errors=True)


# --------------------------------------------------------------------------- checks
# Each check takes the Ctx and returns a short detail string (or raises AssertionError).


def test_tools_present(sbx: Ctx) -> str:
    out = {
        "python": sbx.ok("python3 --version"),
        "node": sbx.ok("node --version"),
        "npm": sbx.ok("npm --version"),
        "uv": sbx.ok("uv --version"),
        "git": sbx.ok("git --version"),
        "rg": sbx.ok("rg --version | head -1"),
        "jq": sbx.ok("jq --version"),
        "locust": sbx.ok("locust --version"),
        "lhci": sbx.ok("lhci --version"),
        "graphify": sbx.ok("graphify --version"),
        "chromium": sbx.ok("$CHROME_PATH --version"),
    }
    assert out["python"].startswith("Python 3.12"), out["python"]
    assert out["node"].startswith("v22."), out["node"]
    return "; ".join(f"{k}={v.splitlines()[0]}" for k, v in out.items())


def test_playwright_chromium_launches(sbx: Ctx) -> str:
    py = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    b = p.chromium.launch()\n"
        "    pg = b.new_page()\n"
        "    pg.set_content('<h1 id=x>hello</h1>')\n"
        "    print(pg.inner_text('#x'), b.version)\n"
        "    b.close()\n"
    )
    out = sbx.ok(f"python3 - <<'EOF'\n{py}EOF", timeout=120)
    assert out.startswith("hello"), out
    node = sbx.ok("NODE_PATH=$(npm root -g) node -e \"require('playwright').chromium.launch()"
                  ".then(async b=>{const p=await b.newPage();await p.setContent('<p>ok</p>');"
                  "console.log(await p.textContent('p'));await b.close()})\"", timeout=120)
    assert node == "ok", node
    return f"python+node playwright chromium OK ({out})"


def test_graphify_runs(sbx: Ctx) -> str:
    sbx.ok("mkdir -p /tmp/g && printf 'def a():\\n    return b()\\n\\ndef b():\\n    return 1\\n' > /tmp/g/m.py")
    sbx.ok("cd /tmp/g && graphify update . --no-cluster", timeout=120)
    out = sbx.ok("ls /tmp/g/graphify-out")
    assert "graph.json" in out, out
    return "graphify update built graph.json offline"


def test_allowlisted_egress_works(sbx: Ctx) -> str:
    code = sbx.ok("curl -sS -o /dev/null -w '%{http_code}' https://pypi.org/simple/pip/")
    assert code == "200", code
    sbx.ok("pip download --no-deps --no-cache-dir -q -d /tmp/dl six && ls /tmp/dl/six-*", timeout=180)
    npm = sbx.ok("npm view left-pad version", timeout=120)
    gh = sbx.ok("git ls-remote https://github.com/octocat/Hello-World HEAD", timeout=60)
    assert gh, "empty ls-remote"
    return f"pypi 200, pip download six OK, npm view left-pad={npm}, git ls-remote github OK"


def test_blocked_host_fails(sbx: Ctx) -> str:
    r = sbx.sh("curl -sS --max-time 20 https://example.com")
    assert r["exit_code"] != 0, f"example.com reachable!\n{r['stdout'][:300]}"
    code = sbx.sh("curl -s --max-time 20 -o /dev/null -w '%{http_code}' http://example.com")["stdout"].strip()
    assert code == "403", f"http://example.com returned {code}, expected proxy 403"
    # example.com may not resolve on every network, so also probe resolvable hosts and
    # require the proxy's own 403 on CONNECT (proves the ACL, not DNS, blocked it).
    for host in ("en.wikipedia.org", "www.google.com", "api.github.com"):
        r2 = sbx.sh(f"curl -s --max-time 20 -o /dev/null -w '%{{http_connect}}' https://{host}")
        assert r2["exit_code"] != 0 and r2["stdout"].strip() == "403", f"{host}: {r2}"
    return (f"https://example.com exit={r['exit_code']} ({r['stderr'].strip()[:60]}); http://example.com -> 403; "
            "CONNECT to en.wikipedia.org / www.google.com / api.github.com -> 403")


def test_direct_egress_without_proxy_fails(sbx: Ctx) -> str:
    results = {}
    for target in ("https://pypi.org", "https://1.1.1.1", "http://host.docker.internal", "http://169.254.169.254"):
        r = sbx.sh(f"curl -sS --noproxy '*' --max-time 8 {target}")
        assert r["exit_code"] != 0, f"direct connection to {target} succeeded!"
        results[target] = r["exit_code"]
    dns = sbx.sh("getent hosts example.com")
    assert dns["exit_code"] != 0, f"external DNS resolves inside sandbox: {dns['stdout']}"
    return f"direct (no proxy) blocked: {results}; external DNS unresolvable"


def test_proxy_refuses_private_and_odd_ports(sbx: Ctx) -> str:
    for url in ("http://host.docker.internal/", "http://169.254.169.254/latest/meta-data/",
                "http://127.0.0.1:3128/", "https://pypi.org:8443/"):
        r = sbx.sh(f"curl -s --max-time 10 -o /dev/null -w '%{{http_code}}' {url}")
        assert r["exit_code"] != 0 or r["stdout"].strip() in ("403", "000"), f"{url} -> {r['stdout']}"
    return "host.docker.internal, metadata IP, proxy-loopback, non-443 CONNECT all refused"


def test_no_secrets_in_env(sbx: Ctx) -> str:
    env = sbx.ok("env -0 | tr '\\0' '\\n'")
    pairs = [ln.split("=", 1) for ln in env.splitlines() if "=" in ln]
    names = [n for n, _ in pairs]
    bad = [n for n, v in pairs if SECRET_NAME.search(n) and v.strip()]  # empty values are harmless
    assert not bad, f"suspicious env names: {bad}"
    assert not SECRET_VALUE.search(env), "secret-looking value in env"
    info = json.loads(sb._docker("inspect", sbx.name).stdout)[0]
    declared = info["Config"]["Env"]
    assert not any((SECRET_NAME.search(e.split("=", 1)[0]) and e.split("=", 1)[1].strip()) or SECRET_VALUE.search(e)
                   for e in declared), declared
    files = sbx.sh("ls -d ~/.ssh ~/.git-credentials ~/.netrc ~/.aws ~/.config/gh /root /var/run/docker.sock "
                   "/run/docker.sock 2>/dev/null; true")["stdout"].split()
    assert files in ([], ["/root"]), f"credential paths present: {files}"
    sbx.ok("test ! -r /root/.ssh")
    helper = sbx.sh("git config --get-all credential.helper")["stdout"].strip()
    assert helper == "", f"git credential helper set: {helper!r}"
    return f"{len(names)} env vars, none secret-like; no ~/.ssh/.netrc/.git-credentials/docker.sock; no git cred helper"


def test_runs_as_non_root(sbx: Ctx) -> str:
    uid = sbx.ok("id -u")
    who = sbx.ok("id -un")
    assert uid != "0" and who == "agent", (uid, who)
    assert sbx.sh("command -v sudo su-exec doas")["stdout"].strip() == "", "privilege escalation tool present"
    status = sbx.ok("grep -E '^(CapEff|CapPrm|CapBnd|NoNewPrivs)' /proc/self/status")
    fields = dict(re.split(r":\s+", ln, maxsplit=1) for ln in status.splitlines())
    assert int(fields["CapEff"], 16) == 0 and int(fields["CapBnd"], 16) == 0, fields
    assert fields["NoNewPrivs"] == "1", fields
    return f"uid={uid}({who}), CapEff=CapBnd=0, NoNewPrivs=1"


def test_worktree_writable_root_readonly(sbx: Ctx) -> str:
    sbx.ok("echo from-sandbox > /workspace/written.txt && cat /workspace/README.md")
    assert (sbx.worktree / "written.txt").read_text().strip() == "from-sandbox"
    sbx.ok("git -C /workspace init -q && git -C /workspace status --short | head -1")
    r = sbx.sh("touch /usr/local/bin/evil")
    assert r["exit_code"] != 0, "root filesystem is writable"
    sbx.ok("touch /tmp/ok ~/ok")
    return "worktree write visible on host, git works in /workspace; / is read-only; /tmp and ~ writable (tmpfs)"


def test_resource_limits(sbx: Ctx) -> str:
    cpu = sbx.ok("cat /sys/fs/cgroup/cpu.max").split()
    mem = sbx.ok("cat /sys/fs/cgroup/memory.max")
    pids = sbx.ok("cat /sys/fs/cgroup/pids.max")
    assert int(cpu[0]) / int(cpu[1]) == CPUS, cpu
    assert int(mem) == MEMORY_BYTES, mem
    assert int(pids) == PIDS, pids
    swap = sbx.sh("cat /sys/fs/cgroup/memory.swap.max")["stdout"].strip()
    return f"cpu.max={' '.join(cpu)} ({CPUS} cpus), memory.max={mem} ({MEMORY}), pids.max={pids}, swap.max={swap or 'n/a'}"


def test_labels_and_networks(sbx: Ctx) -> str:
    info = json.loads(sb._docker("inspect", sbx.name).stdout)[0]
    labels = info["Config"]["Labels"]
    assert labels.get(sb.LABEL) == "1" and labels.get(sb.TICKET) == sbx.ticket, labels
    nets = list(info["NetworkSettings"]["Networks"])
    assert nets == [sb.SANDBOX_NET], nets
    net = json.loads(sb._docker("network", "inspect", sb.SANDBOX_NET).stdout)[0]
    assert net["Internal"] is True and net["Labels"].get(sb.LABEL) == "1", net
    egress = json.loads(sb._docker("network", "inspect", sb.EGRESS_NET).stdout)[0]
    assert egress["Labels"].get(sb.LABEL) == "1"
    attached = sorted(c["Name"] for c in egress["Containers"].values())
    assert attached == [sb.PROXY_NAME], f"unexpected containers on egress net: {attached}"
    assert sbx.name in [s["name"] for s in sb.list_sandboxes()]
    return f"labels {sb.LABEL}=1 {sb.TICKET}={sbx.ticket}; only on {sb.SANDBOX_NET} (internal); egress net has only the proxy"


def test_exec_timeout_and_truncation(sbx: Ctx) -> str:
    r = sbx.sh("sleep 30", timeout=2)
    assert r["timed_out"] and r["exit_code"] in (124, 137) and r["duration_s"] < 15, r
    big = sbx.sh("head -c 3000000 /dev/zero | tr '\\0' 'x'; echo err >&2", max_output=64 * 1024)
    assert big["stdout_bytes"] == 3_000_000 and big["stdout_truncated"], {k: v for k, v in big.items() if k != "stdout"}
    assert len(big["stdout"]) < 70_000 and "truncated" in big["stdout"]
    assert big["stderr"].strip() == "err" and not big["stderr_truncated"]
    return f"timeout -> exit {r['exit_code']} in {r['duration_s']}s; 3MB stdout truncated to {len(big['stdout'])} chars, size reported"


def test_worktree_git_pointer_is_read_only(sbx: Ctx) -> str:
    """A linked worktree's .git file can't be rewritten, removed or replaced from inside (SEC-1)."""
    wt = Path(tempfile.mkdtemp(prefix="factory-sbx-selftest-git-"))
    pointer = "gitdir: /host/only/repo/.git/worktrees/x\n"
    (wt / ".git").write_text(pointer)
    ticket = f"selftest-git-{os.getpid()}"
    name = sb.start(ticket, wt, cpus=CPUS, memory=MEMORY, pids_limit=PIDS)
    try:
        for attempt in ("echo 'gitdir: /tmp/evil' > /workspace/.git", "rm -f /workspace/.git",
                        "mv /workspace/.git /workspace/old", "mkdir -p /tmp/e && ln -sf /tmp/e /workspace/.git"):
            r = sb.exec(name, attempt, timeout_s=30)
            assert r["exit_code"] != 0, f"allowed: {attempt}"
        assert (wt / ".git").read_text() == pointer, "the host's .git file changed"
    finally:
        sb.stop(name)
        shutil.rmtree(wt, ignore_errors=True)
    return "write, rm, mv and replace of /workspace/.git all refused; host pointer unchanged"


CHECKS = [
    test_tools_present,
    test_playwright_chromium_launches,
    test_graphify_runs,
    test_allowlisted_egress_works,
    test_blocked_host_fails,
    test_direct_egress_without_proxy_fails,
    test_proxy_refuses_private_and_odd_ports,
    test_no_secrets_in_env,
    test_runs_as_non_root,
    test_worktree_writable_root_readonly,
    test_worktree_git_pointer_is_read_only,
    test_resource_limits,
    test_labels_and_networks,
    test_exec_timeout_and_truncation,
]


# --------------------------------------------------------------------------- pytest glue

try:
    import pytest

    @pytest.fixture(scope="module")
    def sbx():
        ctx = Ctx()
        yield ctx
        ctx.close()

    # checks return a detail string for the stdlib runner; pytest only cares that they don't raise
    pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestReturnNotNoneWarning")
except ImportError:  # stdlib runner below does not need pytest
    pass


# --------------------------------------------------------------------------- stdlib runner


def run_selftest() -> int:
    print(f"factory sandbox selftest  image={sb.IMAGE}")
    size = sb._docker("image", "inspect", sb.IMAGE, "--format", "{{.Size}}", check=False).stdout.strip()
    if not size:
        print(f"FAIL image {sb.IMAGE} not built (python sandbox.py build)")
        return 1
    print(f"image size: {int(size) / 1e9:.2f} GB")
    print(f"allowlist: {', '.join(sb.allowlist())}")
    t0 = time.monotonic()
    ctx = Ctx()
    print(f"sandbox: {ctx.name}  worktree={ctx.worktree}\n")
    failures = 0
    try:
        for check in CHECKS:
            t = time.monotonic()
            try:
                detail = check(ctx)
                print(f"PASS {check.__name__:42} ({time.monotonic() - t:5.1f}s) {detail}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                msg = str(exc).strip() or traceback.format_exc(limit=2)
                print(f"FAIL {check.__name__:42} ({time.monotonic() - t:5.1f}s) {type(exc).__name__}: {msg[:1500]}")
    finally:
        ctx.close()
    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} checks passed in {time.monotonic() - t0:.0f}s")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run_selftest())
