# factory/sandbox: per-ticket execution sandbox

Agents reason on the host. Every command they run (bash, tests, builds, browsers) runs
inside a per-ticket Docker container that holds **no credentials** and can reach **only
the hosts in `proxy/allowlist.txt`**.

```
 host (agents, credentials)                       Docker
 ─────────────────────────                        ──────────────────────────────────────────────
 sandbox.exec(name, cmd) ── docker exec ──▶  factory-sbx-<ticket>   (network: factory-sandbox-net, --internal)
                                               │  HTTP(S)_PROXY=http://egress-proxy:3128
                                               ▼
                                             factory-egress-proxy (squid, default-deny allowlist)
                                               │  attached to BOTH networks; nothing else is
                                               ▼
                                             factory-egress-net (normal bridge) ──▶ internet (allowlisted hosts only)
```

## Files

| File | Purpose |
|---|---|
| `Dockerfile` | `factory-sandbox:<version>` image: Python 3.12 + uv, Node 22 LTS + npm, git, Playwright + Chromium (baked in), Locust, `@lhci/cli`, ripgrep, jq, graphify. User `agent` (uid 1000), workdir `/workspace`. |
| `proxy/Dockerfile` | `factory-egress-proxy:<version>`: Alpine + squid, run as the `squid` user. |
| `proxy/squid.conf` | Default-deny proxy config (bind-mounted read-only). |
| `proxy/allowlist.txt` | The egress allowlist. Plain text, one host per line. |
| `sandbox.py` | Python API + CLI (standard library only, shells out to `docker`). |
| `test_sandbox.py` | Self-test against the real image and proxy (pytest or `sandbox.py selftest`). |

Pinned versions: base `python:3.12.16-slim-bookworm` and `alpine:3.22.8` (by digest), uv 0.13.14
(by digest), Node 22.24.0 (SHA256-verified tarball), Playwright 1.66.0 (Python and Node; Chromium
"Chrome for Testing" 160.0.8195.19), Locust 2.48.0, @lhci/cli 0.17.0, graphifyy 0.9.129, squid 6.12-r0.
Debian packages (git, ripgrep, jq, curl, Chromium's libs) come from bookworm and are not version-pinned.

## Usage

```bash
cd factory/sandbox
python sandbox.py build                 # build both images (prints image size)
python sandbox.py up                    # create networks + start the proxy (start() does this too)
python sandbox.py start TICKET-42 /path/to/worktree [--cpus 2 --memory 4g]   # -> factory-sbx-ticket-42
python sandbox.py exec factory-sbx-ticket-42 -- 'uv run pytest -q' [--timeout 900] [--json]
python sandbox.py ls
python sandbox.py stop factory-sbx-ticket-42
python sandbox.py cleanup               # remove every factory sandbox container
python sandbox.py cleanup --all         # ...and the proxy + factory networks
python sandbox.py selftest              # or: pytest -q test_sandbox.py
```

From Python:

```python
import sandbox
name = sandbox.start("TICKET-42", worktree_path, cpus=2, memory="4g")
r = sandbox.exec(name, "npm test", timeout_s=600)
# r = {exit_code, stdout, stderr, duration_s, timed_out,
#      stdout_bytes, stderr_bytes, stdout_truncated, stderr_truncated}
sandbox.stop(name)
```

- A string `cmd` runs under `bash -c`; a list runs as argv.
- Timeouts run inside the container (`timeout --kill-after=5`), so the process really dies;
  exit code 124 (or 137 if it had to be killed), `timed_out=True`.
- Output is spooled to temp files on the host and capped at 256 KiB per stream (head 3/4 + tail 1/4
  with a `[truncated: N of M bytes omitted]` marker); `*_bytes` always reports the original size.
- `start()` reuses a running sandbox for the same ticket and worktree, otherwise recreates it.

## Extending the allowlist

Edit `proxy/allowlist.txt` (squid `dstdomain` syntax), then:

```bash
python sandbox.py reload     # validates the config, then squid -k reconfigure; no restarts needed
```

`pypi.org` allows exactly that host; `.example.com` allows `example.com` and all subdomains.
Lines starting with `#` are comments. Only ports 80 and 443 are ever allowed.

Current allowlist: `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org`, `github.com`,
`codeload.github.com`, `objects.githubusercontent.com`, `api.anthropic.com`, `api.firecrawl.dev`,
`playwright.azureedge.net`, `cdn.playwright.dev`, `playwright.download.prss.microsoft.com`.
(Playwright 1.66 downloads from `cdn.playwright.dev`; the browsers are already baked in, so these
are only needed if a project pins a different Playwright version.)

## Security properties and how each is enforced

| Property | Enforcement | Checked by selftest |
|---|---|---|
| No internet except the allowlist | Sandboxes are only on `factory-sandbox-net`, created with `--internal` (no gateway, no NAT). The proxy is the only container on both networks. Squid denies everything not in `allowlist.txt`. | `test_allowlisted_egress_works`, `test_blocked_host_fails`, `test_direct_egress_without_proxy_fails` |
| No DNS exfiltration / direct IP access | Internal network: external names do not resolve and IP connections have no route. | `test_direct_egress_without_proxy_fails` |
| No access to host, LAN, cloud metadata | Internal network has no route to `host.docker.internal`/LAN; squid additionally denies private, loopback and link-local destinations, and CONNECT to any port but 443. | `test_proxy_refuses_private_and_odd_ports` |
| No credentials in the sandbox | Image contains no secrets, SSH keys, `.netrc`, `.git-credentials`; system git `credential.helper` is empty. `start()` passes only the proxy variables, never host env. Docker socket is never mounted. | `test_no_secrets_in_env` |
| Non-root, no privilege escalation | `--user 1000:1000`, `--cap-drop ALL`, `--security-opt no-new-privileges`, no sudo in image. | `test_runs_as_non_root` |
| Immutable image filesystem | `--read-only` root; tmpfs for `/tmp` (1g), `/var/tmp` (256m), `/home/agent` (2g, caches). Only `/workspace` (the worktree) is a writable bind mount. | `test_worktree_writable_root_readonly` |
| Resource limits | `--cpus`, `--memory` = `--memory-swap` (no swap), `--pids-limit 512`, `nofile` ulimit, `--shm-size 512m`, `--init` reaps zombies. | `test_resource_limits` |
| Safe cleanup | Every container and network carries `factory.sandbox=1` (+ `factory.role`, `factory.ticket`). `stop`/`cleanup_all` filter on those labels and re-check them before removing; names are never trusted alone. | `test_labels_and_networks` |
| Proxy hardening | Runs as `squid` user, read-only root, `--cap-drop ALL`, no-new-privileges, 256 MB / 0.5 CPU, no caching, no `Via`/`X-Forwarded-For`. | |

### Known limits (not enforced)

- **Exfiltration through allowlisted hosts.** Squid sees only the hostname of HTTPS traffic (no TLS
  interception), so code in a sandbox can send workspace data to any allowlisted host, e.g. to a
  GitHub repo or Anthropic API account using a token the attacker supplies in a prompt-injected
  file. Keep the allowlist short; drop `api.anthropic.com`/`api.firecrawl.dev` if sandboxed code
  never needs them directly.
- **Kernel isolation.** Standard Docker (runc + default seccomp) under the Docker Desktop VM; no
  gVisor/Kata. A kernel exploit would escape the container (into the VM, not macOS).
- **Disk usage in `/workspace`** is not quota-limited (it is a host bind mount).
- **Linux hosts:** the bind-mounted worktree must be writable by uid 1000. Docker Desktop on macOS
  maps ownership automatically.
- Debian packages are not version-pinned (only the base image digest is).
- **iCloud (macOS):** `~/Documents` may be iCloud-synced. Keep ticket worktrees (which get `.venv`,
  `node_modules`, build output) outside it or under a `*.nosync` folder; iCloud hides `.pth` files in
  venvs and creates "foo 2" conflict copies. The selftest's temp worktree lives in `$TMPDIR`, and
  nothing in this folder creates a venv, cache or database.
- Anyone who can edit `proxy/allowlist.txt` on the host can widen egress; treat it as config under review.

## graphify

PyPI package `graphifyy`, CLI `graphify` (plus `graphify-mcp`). In the sandbox it is installed with
`uv tool install` into `/opt/uv-tools`; `graphify update <dir>` builds `graphify-out/graph.json`
offline with no setup. `graphify install` only installs an assistant skill for host-side agents
(e.g. `~/.claude/skills/graphify`), so it is not run in the image.
