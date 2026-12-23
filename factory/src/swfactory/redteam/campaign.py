"""A red-team campaign (Phase 7): recon → exploit → re-verify → triage → file, against a staging replica only.

    factory redteam run [--plant idor-tasks]     # a campaign against a fresh replica; files confirmed bugs
    factory redteam verify FINDING_ID            # replay a finding's chain on today's main: fixed or still there
    factory redteam status                       # campaigns, findings and the red-team metrics

1. Prepare: the staging replica is built from a throwaway checkout of the pilot (plus any declared plant from
   security/plants/, never pushed), with an unplanted control build beside it. It runs on an internal Docker
   network with no internet, read-only, with no capabilities, seeded only with data the campaign creates.
2. Recon: the toolbox maps the API from its OpenAPI document; the recon agent turns it into hypotheses.
3. Exploit: the exploit agent picks the operations to probe; code drops anything the scope forbids; the toolbox
   probes them and records every confirmed step as a re-runnable script (the kill chain, runs/redteam/<id>/).
4. Re-verify: the chain is replayed on a fresh container (it must still work), and on the control build (it must
   fail there, which proves the finding is the target's, not the probe's).
   Every operation keeps a row (surface.py): proven, blocked, or why nobody knows. Routes the source declares and
   the API description leaves out are listed too, and operations served by a file with an open source finding go
   first. With --scanners, nuclei and ZAP also look at the running copy (dast.py).
5. Triage and file: the triage agent writes severity, impact, CWE and fix; a verified finding becomes a bug in the
   tracker (Critical when the chain reads and writes another user's data), with a macOS notification. A campaign
   with a plant is an exercise: its bug is filed but not assigned to the Factory Bot (the real code is fine).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml

from .. import db
from ..config import Factory
from ..harness import HarnessContext, run_agent
from ..lessons import Lessons
from ..schemas import Edit, ReconReport, TriageReport
from ..workspace import Workspace
from . import dast, generate, probes, steps, surface

PROBES = Path(probes.__file__)
STEPS = Path(steps.__file__)
BROWSER = Path(__file__).with_name("browser.py")  # read by the browser container; nothing here imports Playwright


@dataclass
class Plant:
    name: str
    repo: str
    cwe: str
    edits: list[Edit]


def load_scope(f: Factory, repo: str | None = None) -> dict:
    """A repo's rules of engagement: security/scopes/<repo>.yaml, else the factory-wide security/scope.yaml. A scope
    names the repo it is for, and a repo the factory does not know is refused before anything is built."""
    own = f.root / "security" / "scopes" / f"{repo}.yaml"
    scope = yaml.safe_load((own if repo and own.exists() else f.root / "security" / "scope.yaml").read_text())
    if repo and scope.get("repo") != repo:
        raise ValueError(f"no scope for {repo}: add security/scopes/{repo}.yaml")
    if scope.get("repo") not in f.spec.repos:
        raise ValueError(f"the scope is for {scope.get('repo')!r}, which is not a repo in factory.yaml")
    return scope


def load_plant(f: Factory, name: str) -> Plant:
    d = yaml.safe_load((f.root / "security" / "plants" / f"{name}.yaml").read_text())
    return Plant(d["name"], d["repo"], d.get("cwe", ""), [Edit.model_validate(e) for e in d["edits"]])


class Staging(Protocol):
    def prepare(self, plants: list[Plant]) -> None: ...

    def prepare_main(self) -> None: ...

    def source(self) -> Path | None: ...

    def scanner(self, out: Path, name: str) -> str: ...

    def recon(self, out: Path, control: bool = False) -> dict: ...

    def attack(self, out: Path, campaign: str, plan: list[str]) -> dict: ...

    def replay(self, out: Path, script: str, control: bool = False) -> tuple[bool, str]: ...

    def prove(self, out: Path, proof: dict, *, control: bool = False, fresh: bool = False) -> dict: ...

    spent: int
    workers: int

    def teardown(self) -> None: ...


# ---------------------------------------------------------------------------------------------------- docker


def _sh(*args: str, timeout: int = 900, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])} failed: {(p.stderr or p.stdout).strip()[-1500:]}")
    return p


def _remaining(scope: dict, spent: int, workers: int = 1) -> dict | None:
    """The scope with what is left of the campaign's request budget, or None when it is spent. Each proof runs with
    its own client, so without this the cap would quietly become per proof. Proofs that run at once share what is
    left, and the rate limit, between them."""
    left = (scope.get("max_requests", 500) - spent) // workers
    return None if left <= 0 else {**scope, "max_requests": left, "max_rps": scope.get("max_rps", 20) / workers}


SPENT = {"outcome": steps.INCONCLUSIVE, "reason": "the campaign's request budget is spent", "control_ok": False}


class DockerStaging:
    """The real replica: target and toolbox containers on an internal network (no route out)."""

    TOOLBOX = "factory-redteam-toolbox:0.1"
    BROWSER_IMAGE = "factory-redteam-browser:0.1"

    def __init__(self, f: Factory, workspace: Workspace, campaign: str, scope: dict, tree: Path | None = None):
        self.target_path: Path | None = None
        self.tree = tree  # attack this working tree (a ticket's change) instead of a checkout of main
        self.f, self.ws, self.c, self.scope = f, workspace, campaign, scope
        self.net = f"rt-{campaign}"
        self.app = f"rt-{campaign}-app"
        self.spent, self.workers, self.lock = 0, 1, threading.Lock()
        self.images: dict[str, str] = {}
        self.keys: list[str] = []
        # The browser proofs' frontend: a `web` container serving the same build's pages, built the first time one runs.
        self.web = f"rt-{campaign}-web"
        self.paths: dict[str, Path] = {}  # each build's source, so the frontend is built from the same copy as the API
        self.live: str | None = None  # the build the app container is running
        self.web_live: str | None = None  # the build the web container is serving, if it is up
        self.web_lock = threading.Lock()  # not self.lock: a frontend build takes minutes and must not stall the budget

    @property
    def browser(self) -> bool:
        """Browser proofs run here (in their own container), when the scope has any."""
        return bool(self.scope.get("browser_proofs"))

    def _build_target(self, label: str, plants: list[Plant]) -> str:
        repo = self.f.spec.repos[self.scope["repo"]]
        if self.tree is not None and label == "target":
            if plants:
                raise ValueError("a plant is never written into a ticket's own working tree")
            path = self.tree
        else:
            key = f"redteam-{self.c}-{label}"
            path = self.ws.checkout(key, repo.url, repo.default_branch, branch=f"redteam/{self.c}-{label}")
            self.keys.append(key)
        if label == "target":
            self.target_path = path
        self.paths[label] = path
        for p in plants:
            Workspace.apply(path, p.edits, [], True)  # the plant lives only in this throwaway worktree
        tag = f"factory-redteam-app:{self.c}-{label}"
        _sh(
            "docker",
            "build",
            "-q",
            "-t",
            tag,
            "-f",
            str(self.f.root / "security/staging/Dockerfile.app"),
            str(path / "backend"),
            timeout=1200,
        )
        self.images[label] = tag
        return tag

    def prepare(self, plants: list[Plant]) -> None:
        if _sh("docker", "image", "inspect", self.TOOLBOX, check=False).returncode != 0:
            _sh(
                "docker",
                "build",
                "-q",
                "-t",
                self.TOOLBOX,
                "-f",
                str(self.f.root / "security/staging/Dockerfile.toolbox"),
                str(self.f.root / "security/staging"),
            )
        self._build_target("target", plants)
        if plants:
            self._build_target("control", [])
        _sh("docker", "network", "create", "--internal", self.net)  # internal: no internet from either container
        self._start("target")

    def prepare_main(self) -> None:
        """Also build main, as the control: prove(control=True) then says whether main has the flaw too."""
        self._build_target("control", [])

    def _start(self, label: str) -> None:
        with self.web_lock:  # nginx finds `app` once, when it starts: a frontend left up would talk to the old one
            _sh("docker", "rm", "-f", self.web, check=False)
            self.web_live = None
        _sh("docker", "rm", "-f", self.app, check=False)
        self.live = label
        _sh(
            "docker",
            "run",
            "-d",
            "--name",
            self.app,
            "--network",
            self.net,
            "--network-alias",
            "app",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--memory",
            "1g",
            "--cpus",
            "1",
            self.images[label],
        )
        for _ in range(90):
            st = _sh("docker", "inspect", "-f", "{{.State.Health.Status}}", self.app, check=False).stdout.strip()
            if st == "healthy":
                return
            time.sleep(1)
        raise RuntimeError(
            f"the staging target did not become healthy: {_sh('docker', 'logs', self.app, check=False).stderr[-800:]}"
        )

    def _web(self) -> None:
        """Serve the frontend of the build the app is running, on the internal network as http://frontend:8080, and the
        browser image that opens it. Built the first time a browser proof needs them; a campaign with none never
        builds a frontend."""
        with self.web_lock:
            label = self.live
            if label is None:
                raise RuntimeError("the staging target is not running")
            if self.web_live == label:
                return
            here = self.f.root / "security/staging"
            if _sh("docker", "image", "inspect", self.BROWSER_IMAGE, check=False).returncode != 0:
                _sh(
                    "docker",
                    "build",
                    "-q",
                    "-t",
                    self.BROWSER_IMAGE,
                    "-f",
                    str(here / "Dockerfile.browser"),
                    str(here),
                    timeout=1800,
                )
            key = f"web-{label}"
            if key not in self.images:
                frontend = self.paths[label] / (self.scope.get("browser") or {}).get("frontend_dir", "frontend")
                tag = f"factory-redteam-web:{self.c}-{label}"
                _sh("docker", "build", "-q", "-t", tag, "-f", str(here / "Dockerfile.web"), str(frontend), timeout=1800)
                self.images[key] = tag
            _sh("docker", "rm", "-f", self.web, check=False)
            _sh(
                "docker",
                "run",
                "-d",
                "--name",
                self.web,
                "--network",
                self.net,
                "--network-alias",
                "frontend",  # not "web": Chromium's HSTS preload list would send http://web to https
                "--read-only",
                "--tmpfs",
                "/tmp",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--memory",
                "256m",
                "--cpus",
                "0.5",
                self.images[key],
            )
            for _ in range(30):
                up = _sh(
                    "docker", "exec", self.web, "wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/", check=False
                )
                if up.returncode == 0:
                    self.web_live = label
                    return
                time.sleep(1)
            raise RuntimeError(
                f"the staging frontend did not start: {_sh('docker', 'logs', self.web, check=False).stderr[-500:]}"
            )

    def _browser(self, out: Path, name: str, run: str) -> subprocess.CompletedProcess:
        """Run one browser proof in headless Chromium, in its own container on the internal network: it reaches only
        the staging API and frontend, and the proof aborts any request to anything else."""
        self._web()
        return _sh(
            "docker",
            "run",
            "--rm",
            "--network",
            self.net,
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--memory",
            "1g",
            "--cpus",
            "1",
            "-v",
            f"{BROWSER}:/rt/browser.py:ro",
            "-v",
            f"{PROBES}:/rt/probes.py:ro",
            "-v",
            f"{STEPS}:/rt/steps.py:ro",
            "-v",
            f"{out}:/out",
            self.BROWSER_IMAGE,
            "python",
            "/rt/browser.py",
            "--api",
            "http://app:8000",
            "--frontend",
            "http://frontend:8080",
            "--scope",
            f"/out/{name}.scope.json",
            "--proof",
            f"/out/{name}.json",
            "--out",
            f"/out/{name}.{run}.json",
            timeout=600,
            check=False,
        )

    def _toolbox(self, out: Path, *cmd: str) -> subprocess.CompletedProcess:
        return _sh(
            "docker",
            "run",
            "--rm",
            "--network",
            self.net,
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "-v",
            f"{PROBES}:/rt/probes.py:ro",
            "-v",
            f"{STEPS}:/rt/steps.py:ro",
            "-v",
            f"{out}:/out",
            self.TOOLBOX,
            *cmd,
            timeout=900,
            check=False,
        )

    def _probe(self, out: Path, *args: str) -> None:
        p = self._toolbox(
            out,
            "python",
            "/rt/probes.py",
            "--base",
            "http://app:8000",
            "--scope",
            "/out/scope.json",
            "--out",
            "/out",
            "--campaign",
            self.c,
            *args,
        )
        if p.returncode != 0:
            raise RuntimeError(f"probes failed: {(p.stderr or p.stdout)[-1500:]}")

    def source(self) -> Path | None:
        return self.target_path

    def scanner(self, out: Path, name: str) -> str:
        return dast.in_docker(_sh, self.net, out, self.scope, name)

    def recon(self, out: Path, control: bool = False) -> dict:
        if control:
            self._start("control")
        self._probe(out, "--phase", "recon")
        return json.loads((out / "recon.json").read_text())

    def attack(self, out: Path, campaign: str, plan: list[str]) -> dict:
        (out / "plan.json").write_text(json.dumps(plan))
        self._probe(out, "--phase", "attack", "--plan", "/out/plan.json")
        return json.loads((out / "attack.json").read_text())

    def replay(self, out: Path, script: str, control: bool = False) -> tuple[bool, str]:
        self._start("control" if control else "target")  # a fresh container: nothing left from the attack
        p = self._toolbox(out, "python", f"/out/{script}", "http://app:8000")
        return p.returncode == 0, (p.stdout + p.stderr)[-2000:]

    def prove(self, out: Path, proof: dict, *, control: bool = False, fresh: bool = False) -> dict:
        if control and "control" not in self.images:
            return {"outcome": steps.INCONCLUSIVE, "reason": "no unplanted control build", "control_ok": False}
        if control or fresh:
            self._start("control" if control else "target")  # a fresh container: nothing left from earlier runs
        # A proof the scope lets call an otherwise-forbidden path (only the session proof, for /auth/logout) runs
        # with that path relaxed in its own scope; every other proof keeps the full forbidden list.
        budget = _remaining(steps.scope_for_proof(self.scope, proof), self.spent, self.workers)
        if budget is None:
            return dict(SPENT)
        name = f"proof-{hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()[:12]}"
        # The same proof runs up to three times; each run keeps its own result, so the folder is a readable record.
        run = "control" if control else ("fresh" if fresh else "first")
        (out / f"{name}.json").write_text(json.dumps(proof, indent=2))
        (out / f"{name}.scope.json").write_text(json.dumps(budget, indent=2))
        if proof.get("view"):  # a browser proof (cross-site scripting): it needs the frontend and a real browser
            try:
                p = self._browser(out, name, run)
            except Exception as e:  # noqa: BLE001 - no frontend, no answer: inconclusive, and the campaign goes on
                return {"outcome": steps.INCONCLUSIVE, "reason": f"{type(e).__name__}: {e}"[-500:], "control_ok": False}
        else:
            p = self._toolbox(
                out,
                "python",
                "/rt/steps.py",
                "--base",
                "http://app:8000",
                "--scope",
                f"/out/{name}.scope.json",
                "--proof",
                f"/out/{name}.json",
                "--out",
                f"/out/{name}.{run}.json",
            )
        result = out / f"{name}.{run}.json"
        if p.returncode != 0 or not result.exists():
            return {"outcome": steps.INCONCLUSIVE, "reason": (p.stderr or p.stdout)[-500:], "control_ok": False}
        res = json.loads(result.read_text())
        with self.lock:
            self.spent += res.get("requests", 0)
        return res

    def teardown(self) -> None:
        _sh("docker", "rm", "-f", self.web, check=False)
        _sh("docker", "rm", "-f", self.app, check=False)
        _sh("docker", "network", "rm", self.net, check=False)
        for tag in self.images.values():
            _sh("docker", "rmi", "-f", tag, check=False)
        repo = self.f.spec.repos[self.scope["repo"]]
        for k in self.keys:
            self.ws.remove(k, repo.url)


# ---------------------------------------------------------------------------------------------------- local


class LocalStaging:
    """A replica given as URLs (tests, or a dev server you started yourself): `target` and an optional
    `control`. `on_prepare(plants)` lets the caller build them. Probes run in this process. With `frontend` (and
    `control_frontend`, the control's pages) it also runs the browser proofs, in this process's Playwright."""

    def __init__(
        self,
        target: str,
        control: str | None = None,
        on_prepare=None,
        frontend: str | None = None,
        control_frontend: str | None = None,
    ):
        self.target, self.control_url, self.on_prepare = target, control, on_prepare
        self.frontend, self.control_frontend = frontend, control_frontend
        self.scope: dict = {}
        self.spent, self.workers, self.lock = 0, 1, threading.Lock()
        self.tree: Path | None = None  # its source, when the caller has it

    def prepare(self, plants: list[Plant]) -> None:
        if self.on_prepare:
            self.on_prepare(plants)

    def prepare_main(self) -> None:
        pass  # the caller gave main's URL as `control`

    def source(self) -> Path | None:
        return self.tree

    def scanner(self, out: Path, name: str) -> str:
        raise RuntimeError("a target given as a URL is not scanned")

    def recon(self, out: Path, control: bool = False) -> dict:
        import httpx

        with httpx.Client(base_url=self.control_url if control else self.target, timeout=10) as c:
            return probes.run_recon(c, self.scope, out)

    def attack(self, out: Path, campaign: str, plan: list[str]) -> dict:
        import httpx

        with httpx.Client(base_url=self.target, timeout=10) as c:
            return probes.run_attack(c, self.target, self.scope, out, campaign, plan)

    def replay(self, out: Path, script: str, control: bool = False) -> tuple[bool, str]:
        import sys

        url = self.control_url if control else self.target
        if url is None:
            return False, "no control target"
        p = subprocess.run([sys.executable, str(out / script), url], capture_output=True, text=True, timeout=120)
        return p.returncode == 0, (p.stdout + p.stderr)[-2000:]

    def prove(self, out: Path, proof: dict, *, control: bool = False, fresh: bool = False) -> dict:
        import httpx

        url = self.control_url if control else self.target
        if url is None:
            return {"outcome": steps.INCONCLUSIVE, "reason": "no unplanted control target", "control_ok": False}
        # A proof the scope lets call an otherwise-forbidden path (only the session proof, for /auth/logout) runs
        # with that path relaxed in its own scope; every other proof keeps the full forbidden list.
        budget = _remaining(steps.scope_for_proof(self.scope, proof), self.spent, self.workers)
        if budget is None:
            return dict(SPENT)
        if proof.get("view"):
            site = self.control_frontend if control else self.frontend
            if site is None:
                return {"outcome": steps.INCONCLUSIVE, "reason": "no frontend to open the page on", "control_ok": False}
            res = _in_browser(url, site, budget, proof)
        else:
            with httpx.Client(base_url=url, timeout=10) as c:
                res = steps.run_proof(probes.Guard(c, budget), budget, proof)
        with self.lock:
            self.spent += res.get("requests", 0)
        return res

    @property
    def browser(self) -> bool:
        return self.frontend is not None

    def teardown(self) -> None:
        pass


def _in_browser(api: str, frontend: str, scope: dict, proof: dict) -> dict:
    """One browser proof in a Playwright of its own, on a thread of its own: Playwright's sync API refuses to start
    inside a running event loop (the console's), or beside another sync Playwright on the same thread."""
    from . import browser as rb

    box: dict = {}

    def go() -> None:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                b = p.chromium.launch()
                try:
                    box["res"] = rb.run_browser_proof(b, api, frontend, scope, proof)
                finally:
                    b.close()
        except Exception as e:  # noqa: BLE001 - no Playwright, or the proof itself is wrong: nothing was learned
            box["res"] = {
                "outcome": steps.INCONCLUSIVE,
                "reason": f"{type(e).__name__}: {e}"[:300],
                "control_ok": False,
            }

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join()
    return box["res"]


# ---------------------------------------------------------------------------------------------------- the campaign


def fingerprint(plants: list[str], ops: list[str]) -> str:
    return hashlib.sha256(json.dumps([sorted(plants), sorted(ops)]).encode()).hexdigest()[:16]


def run_campaign(
    ctx: HarnessContext,
    tracker,
    staging: Staging,
    plants: list[str],
    *,
    file: bool = True,
    notify=None,
    campaign: str | None = None,
    repo: str | None = None,
    scanners: bool = False,
) -> dict:
    f, con = ctx.factory, ctx.con
    scope = load_scope(f, repo)
    loaded = [load_plant(f, p) for p in plants]
    cid = campaign or time.strftime("rt-%Y%m%d-%H%M%S")
    out = f.path(f.spec.paths.runs) / "redteam" / cid
    out.mkdir(parents=True, exist_ok=True)
    (out / "scope.json").write_text(json.dumps(scope, indent=2))
    if isinstance(staging, LocalStaging):
        staging.scope = scope
    started = time.time()
    con.execute(
        "INSERT INTO redteam_campaigns (id, target, plants, started_at, status) VALUES (?, ?, ?, ?, 'running')",
        (cid, scope["repo"], ",".join(plants), started),
    )
    db.event(con, None, "redteam_started", started, campaign=cid, plants=plants)
    summary: dict = {"campaign": cid, "plants": plants, "out": str(out), "findings": []}
    try:
        staging.prepare(loaded)
        rec = staging.recon(out)
        ops = rec["operations"]
        where, missing = _declared(staging, ops)
        surface.start(con, cid, ops, missing, scope, time.time())
        hints = surface.suspects(con, scope["repo"], where)
        asked = {"operations": ops, "scope": _rules(scope)}
        if hints:
            asked["source_findings"] = hints
        report: ReconReport = _agent(ctx, cid, "recon", asked)
        attackers = f.spec.security.attackers
        chosen = _plan(ctx, cid, [h.model_dump() for h in report.hypotheses], scope, attackers)
        known = {f"{o['method']} {o['path']}": o for o in ops}
        # Every in-scope operation that has an attack shape is probed, even if recon or the agent left it out, so a
        # provable route (a members list, a declared proof) is never skipped for want of a hypothesis.
        # Browser proofs (cross-site scripting) need a frontend and a browser; a staging without them says so as a gap.
        in_browser = bool(getattr(staging, "browser", False))
        # A browser proof may target a frontend-only route (a reflected-XSS page), which has no API operation to
        # hang off. Add a stub for each such op so it is planned and run like any other shape; a real API op keeps
        # its own entry. Without the frontend and browser, these cannot run, so they are left out (reported as a gap).
        if in_browser:
            for bp in generate.browser_proofs_for(None, scope):
                method, _, path = bp["op"].partition(" ")
                known.setdefault(bp["op"], {"method": method, "path": path})

        def shapes(op: str) -> list[dict]:
            extra = generate.browser_proofs_for(known[op], scope) if in_browser else []
            return generate.proofs_for(known[op], scope) + extra

        provable = [op for op in known if shapes(op)]
        # What the source findings point at is attacked first, whether or not an agent chose it.
        wanted = list(dict.fromkeys([*hints, *chosen, *provable]))
        plan = [op for op in wanted if op in known and op.split()[0] in scope["allowed_methods"]]
        dropped = sorted(set(chosen) - set(plan))
        if dropped:
            db.event(con, None, "redteam_plan_dropped", time.time(), campaign=cid, ops=dropped)
        staging.spent = rec["requests"]  # recon and the proofs share one campaign budget
        t0, first, proven = time.time(), None, {}
        tally = {steps.REPRODUCED: 0, steps.BLOCKED: 0, steps.INCONCLUSIVE: 0, "skipped": 0}
        # One operation can have several attack shapes (read by id, list leak, cross-tenant create, privilege
        # escalation, signed-out), each its own proof and its own finding.
        shaped: dict[str, list[dict]] = {}
        for op in plan:
            shaped[op] = shapes(op)
            because = "; ".join(hints.get(op, []))[:300]
            if not shaped[op]:  # no attack shape fits this operation
                tally["skipped"] += 1
                db.event(con, None, "redteam_op_skipped", time.time(), campaign=cid, op=op)
                surface.note(con, cid, op, surface.SKIPPED, time.time(), "no proof exists for this shape", because)
            else:
                surface.note(con, cid, op, surface.QUEUED, time.time(), because=because)

        def testing(op: str) -> None:
            surface.note(con, cid, op, surface.TESTING, time.time())

        pairs = [(op, proof) for op in plan for proof in shaped[op]]
        rank = {steps.INCONCLUSIVE: 1, steps.BLOCKED: 2, steps.REPRODUCED: 3}  # an op's worth: its strongest shape
        best: dict[str, dict] = {}
        for op, proof, res in _attack(staging, out, pairs, attackers, testing):
            tally[res["outcome"]] += 1
            if op not in best or rank[res["outcome"]] > rank[best[op]["outcome"]]:
                best[op] = res
            if res["outcome"] == steps.REPRODUCED:
                first = first if first is not None else round(time.time() - t0, 2)
                proven.setdefault((proof["class"], known[op]["path"]), []).append((proof, res))
            elif res["outcome"] == steps.INCONCLUSIVE:
                # Nothing was learned about this shape: say so, rather than let it read as "nothing found".
                db.event(con, None, "redteam_op_inconclusive", time.time(), campaign=cid, op=op, why=res["reason"])
        for op, res in best.items():  # the op's row records its strongest outcome across shapes
            surface.note(con, cid, op, res["outcome"], time.time(), res["reason"])
        summary.update(
            operations=len(ops),
            probed=len(plan),
            proofs_run=len(pairs),
            reproduced=tally[steps.REPRODUCED],
            blocked=tally[steps.BLOCKED],
            inconclusive=tally[steps.INCONCLUSIVE],
            skipped=tally["skipped"],
            requests=staging.spent,
            first_compromise_s=first,
            undocumented=len(missing),
        )
        gaps = [] if scanners else ["nuclei and ZAP were not run"]
        if scanners and not plants:  # a drill's flaw is planted: what is found there says nothing about the repo
            gaps = dast.run(con, scope["repo"], lambda name: staging.scanner(out, name), started)
        if scope.get("browser_proofs") and not in_browser:
            gaps.append("the browser proofs (cross-site scripting) were not run: this staging has no frontend")
        summary["gaps"] = gaps
        con.execute("UPDATE redteam_campaigns SET gaps_json = ? WHERE id = ?", (json.dumps(gaps), cid))
        for (klass, path), group in sorted(proven.items()):
            summary["findings"].append(
                _handle(ctx, tracker, staging, out, cid, plants, loaded, klass, path, group, file=file, notify=notify)
            )
        con.execute(
            "UPDATE redteam_campaigns SET ended_at = ?, operations = ?, requests = ?, first_compromise_s = ?,"
            " status = 'done' WHERE id = ?",
            (time.time(), len(ops), summary["requests"], first, cid),
        )
    except Exception as e:
        con.execute(
            "UPDATE redteam_campaigns SET ended_at = ?, status = 'failed', detail = ? WHERE id = ?",
            (time.time(), f"{type(e).__name__}: {e}"[:1000], cid),
        )
        raise
    finally:
        staging.teardown()
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    db.event(con, None, "redteam_done", time.time(), campaign=cid, findings=len(summary["findings"]))
    return summary


def _declared(staging: Staging, ops: list[dict]) -> tuple[dict[str, str], list[dict]]:
    """Which file serves each operation, and the routes the API description leaves out. Nothing, without the source."""
    tree = staging.source()
    if tree is None:
        return {}, []
    files = subprocess.run(["git", "ls-files", "-z"], cwd=tree, check=True, capture_output=True, text=True).stdout
    return surface.join(ops, surface.routes(tree, [n for n in files.split("\0") if n and (tree / n).is_file()]))


def _plan(ctx: HarnessContext, cid: str, hypotheses: list[dict], scope: dict, attackers: int) -> list[str]:
    """The operations to attack. Several attackers each plan a share of the same map, at the same time."""

    def ask(c: HarnessContext, key: str, share: list[dict]) -> list[str]:
        inputs = {"hypotheses": share, "allowed_methods": scope["allowed_methods"], "scope": _rules(scope)}
        return _agent(c, key, "exploit", inputs).probe_ops

    shares = [s for i in range(attackers) if (s := hypotheses[i::attackers])]
    file = ctx.con.execute("PRAGMA database_list").fetchone()["file"]  # the campaign's own; "" when in memory
    if len(shares) < 2 or not file:
        return ask(ctx, cid, hypotheses)

    def one(i: int, share: list[dict]) -> list[str]:
        own = db.connect(file)  # a connection is not shared by threads
        try:
            return ask(HarnessContext(ctx.factory, own, ctx.harness, ctx.clock), f"{cid}-a{i + 1}", share)
        finally:
            own.close()

    with ThreadPoolExecutor(len(shares)) as pool:
        return [op for ops in pool.map(one, range(len(shares)), shares) for op in ops]


def _attack(staging: Staging, out: Path, pairs: list[tuple[str, dict]], attackers: int, testing):
    """Run every proof, `attackers` at a time, and yield (operation, proof, result). Each proof has its own accounts
    and records, so they do not disturb each other; the database is only written by the caller's thread. An operation
    may appear more than once, once per attack shape."""
    todo = list(pairs)
    with ThreadPoolExecutor(attackers) as pool:
        for i in range(0, len(todo), attackers):
            batch = todo[i : i + attackers]
            for op, _ in batch:
                testing(op)
            staging.workers = len(batch)
            results = list(pool.map(lambda x: staging.prove(out, x[1]), batch))
            staging.workers = 1
            yield from ((op, proof, res) for (op, proof), res in zip(batch, results, strict=True))


def _rules(scope: dict) -> dict:
    return {k: scope[k] for k in ("allowed_methods", "forbidden_paths", "max_requests") if k in scope}


def _agent(ctx: HarnessContext, cid: str, role: str, inputs: dict):
    out, _ = run_agent(ctx, ticket=cid, role=role, stage=role, inputs=inputs, budgeted=False)
    return out


def _impact(proof: dict) -> str:
    return "read" if proof["op"].split()[0] == "GET" else "write"


def _merge(con, into: int, proofs: list[dict], ops: list[str]) -> None:
    """Fold newly proven operations into the open finding for the same flaw, so a retest re-runs all of them. Without
    this, proving a second operation later would park it in a duplicate row that `verify` never looks at."""
    row = con.execute("SELECT ops_json, proofs_json FROM redteam_findings WHERE id = ?", (into,)).fetchone()
    kept = json.loads(row["proofs_json"] or "[]")
    have = {p["op"] for p in kept}
    kept += [p for p in proofs if p["op"] not in have]
    meta = json.loads(row["ops_json"])
    meta["ops"] = sorted(set(meta.get("ops", [])) | set(ops))
    con.execute(
        "UPDATE redteam_findings SET ops_json = ?, proofs_json = ? WHERE id = ?",
        (json.dumps(meta), json.dumps(kept), into),
    )


def _handle(
    ctx, tracker, staging, out: Path, cid: str, plants, loaded, klass: str, path: str, group, *, file: bool, notify
) -> dict:
    """One finding for one flaw on one route: every operation proven on it, each re-run on a fresh target (it must
    reproduce again) and, for an exercise, on the unplanted build (it must not, or the flaw is not the plant's)."""
    con = ctx.con
    now = time.time()
    found = [p for p, _ in group]
    fresh = {p["op"]: staging.prove(out, p, fresh=True) for p in found}
    proofs = [p for p in found if fresh[p["op"]]["outcome"] == steps.REPRODUCED]
    verified = bool(proofs)  # one operation that will not reproduce must not bury the ones that do
    if not verified:  # nothing held up on a fresh target: keep everything, file nothing
        proofs = found
    on_control = {p["op"]: staging.prove(out, p, control=True) for p in proofs} if loaded and verified else {}
    if on_control:
        control_clean = all(r["outcome"] == steps.BLOCKED for r in on_control.values())
    else:  # a real finding: the proof's own legitimate request is the control, on the same build
        control_clean = all(fresh[p["op"]].get("control_ok") for p in proofs)
    confirmed = [{"op": p["op"], "impact": _impact(p)} for p in proofs]
    ops = sorted(c["op"] for c in confirmed)
    evidence = out / f"proofs-{klass}-{_slug(path)}.json"  # what proved it, and how each re-run went: the audit trail
    evidence.write_text(
        json.dumps(
            [{"proof": p, "fresh": fresh[p["op"]], "unplanted": on_control.get(p["op"])} for p in found], indent=2
        )
    )
    (out / f"verify-{klass}-{_slug(path)}.txt").write_text(
        "".join(f"{op}: fresh target {r['outcome']} ({r['reason']})\n" for op, r in fresh.items())
        + "".join(f"{op}: unplanted build {r['outcome']} ({r['reason']})\n" for op, r in on_control.items())
    )
    # The attack shape and its CWE are facts of the proof, not the model's to guess: a privilege-escalation or
    # signed-out finding must not be titled "broken access control". Pass them in and store the proof's own CWE.
    cwe = next((p["cwe"] for p in found), "")
    tri: TriageReport = _agent(
        ctx,
        cid,
        "triage",
        {"confirmed": confirmed, "route": path, "verified": verified, "plants": plants, "klass": klass, "cwe": cwe},
    )
    if cwe:
        tri.cwe = cwe  # the shape fixes the weakness class; don't let the model relabel it
    fp = fingerprint(plants, [klass, path])
    dup = con.execute(
        "SELECT id, ticket FROM redteam_findings WHERE status IN ('open', 'unverified')"
        " AND json_extract(ops_json, '$.fp') = ?",
        (fp,),
    ).fetchone()
    status = "duplicate" if dup else ("open" if verified and control_clean else "unverified")
    cur = con.execute(
        "INSERT INTO redteam_findings (campaign, title, severity, cwe, impact, ops_json, chain_dir, verified,"
        " control_clean, found_at, status, proofs_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            cid,
            tri.title,
            tri.severity,
            tri.cwe,
            tri.impact,
            json.dumps({"ops": ops, "fp": fp, "route": path, "class": klass}),
            str(out),
            int(verified),
            int(control_clean),
            now,
            status,
            json.dumps(proofs),
        ),
    )
    fid = cur.lastrowid
    if dup and verified:
        _merge(con, dup["id"], proofs, ops)
    finding = {
        "id": fid,
        "severity": tri.severity,
        "title": tri.title,
        "route": path,
        "ops": ops,
        "verified": verified,
        "control_clean": control_clean,
        "ticket": None,
        "duplicate_of": dup["id"] if dup else None,
    }
    f = ctx.factory
    worth_filing = file and status == "open"
    public = getattr(tracker, "public", None)
    if worth_filing and public and public(f.spec.tracker.projects[0]):
        # A working exploit must not be posted where everyone can read it.
        finding["not_filed"] = "the issue repo is public: report this one privately"
        if notify:
            notify(f"Red team: {tri.severity}, not filed", f"{tri.title}: {finding['not_filed']}")
    elif worth_filing:
        exercise = bool(plants)
        issue = tracker.create(
            f.spec.tracker.projects[0],
            f"[{tri.severity.capitalize()}] {tri.title}",
            _bug_body(cid, tri, path, confirmed, fresh, on_control, plants, evidence),
            "redteam",
            "Bug",
            assignee=None if exercise else tracker.bot,
            priority=tri.severity,
        )
        con.execute("UPDATE redteam_findings SET ticket = ?, filed_at = ? WHERE id = ?", (issue.key, time.time(), fid))
        finding["ticket"] = issue.key
        db.event(con, issue.key, "redteam_filed", time.time(), campaign=cid, finding=fid, severity=tri.severity)
        if notify:
            # a drill's bug is filed but never taken in, so there is no ticket page to link to
            notify(f"Red team: {tri.severity} {issue.key}", tri.title, ticket=None if exercise else issue.key)
    return finding


def _slug(path: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in path).strip("-")[:60] or "root"


def _bug_body(cid, tri: TriageReport, path, confirmed, fresh: dict, on_control: dict, plants, evidence) -> str:
    lines = [f"Found by the Software Factory red team, campaign {cid}, on the isolated staging replica."]
    if plants:
        lines.append(
            f"EXERCISE: the target carried the planted vulnerability {', '.join(plants)} (security/plants/). The "
            "pilot repository is not affected, so this bug is not assigned to the Factory Bot."
        )
    lines += [
        "",
        f"Impact: {tri.impact}",
        f"Weakness: {tri.cwe}",
        f"Route: {path}",
        "",
        "Proven operations (each re-run from nothing on a fresh target):",
        *[f"- {c['op']}: {c['impact']} as a user with no access: {fresh[c['op']]['outcome']}" for c in confirmed],
    ]
    if on_control:
        lines.append("")
        lines.append("Re-run on the unplanted build (each should be blocked):")
        lines += [f"- {c['op']}: {on_control[c['op']]['outcome']}" for c in confirmed]
    lines += [
        "",
        f"Proofs: {evidence} (staging only; re-run with `factory redteam verify`)",
        "",
        f"Suggested fix: {tri.fix}",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------- metrics


def metrics(con) -> dict:
    last = con.execute(
        "SELECT * FROM redteam_campaigns WHERE status = 'done' ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    fixed = con.execute("SELECT AVG(fixed_at - found_at) FROM redteam_findings WHERE fixed_at IS NOT NULL").fetchone()[
        0
    ]
    return {
        "campaigns": con.execute("SELECT COUNT(*) FROM redteam_campaigns").fetchone()[0],
        "time_to_first_compromise_s": last["first_compromise_s"] if last else None,
        "open_criticals": con.execute(
            "SELECT COUNT(*) FROM redteam_findings WHERE status = 'open' AND severity = 'critical'"
        ).fetchone()[0],
        "mean_time_to_fix_h": round(fixed / 3600, 2) if fixed else None,
        "regressions_caught": con.execute(
            "SELECT COUNT(*) FROM redteam_findings WHERE status = 'regressed'"
        ).fetchone()[0],
    }


def verify_fixed(f: Factory, con, staging: Staging, finding_id: int) -> dict:
    """Re-run a finding's proofs against today's code (no plant). Every proof blocked: fixed. Any proof reproduced:
    still there, or a regression if it had been fixed. Otherwise inconclusive, and the status is left alone: a proof
    that could not run (setup failed, the target broke) says nothing about whether the flaw is gone."""
    row = con.execute("SELECT * FROM redteam_findings WHERE id = ?", (finding_id,)).fetchone()
    if row is None:
        raise KeyError(f"no finding {finding_id}")
    out = Path(row["chain_dir"])
    if not row["proofs_json"]:
        return _verify_legacy(con, staging, row, out)
    proofs = json.loads(row["proofs_json"])
    out.mkdir(parents=True, exist_ok=True)  # it may have been pruned; the re-run writes its results here
    kept = out / "scope.json"
    if hasattr(staging, "scope"):
        # The run folder is pruned after 90 days, so fall back to the repo's scope as it stands today.
        repo = con.execute("SELECT target FROM redteam_campaigns WHERE id = ?", (row["campaign"],)).fetchone()
        staging.scope = json.loads(kept.read_text()) if kept.exists() else load_scope(f, repo and repo["target"])
    try:
        staging.prepare([])
        results = [staging.prove(out, p, fresh=True) for p in proofs]
    finally:
        staging.teardown()
    outcomes = {r["outcome"] for r in results}
    now = time.time()
    if steps.REPRODUCED in outcomes:
        outcome = "reproduced"
        status = "regressed" if row["status"] == "fixed" else row["status"]
        con.execute("UPDATE redteam_findings SET status = ? WHERE id = ?", (status, finding_id))
    elif outcomes == {steps.BLOCKED}:
        outcome, status = "blocked", "fixed"
        con.execute(
            "UPDATE redteam_findings SET status = 'fixed', fixed_at = COALESCE(fixed_at, ?) WHERE id = ?",
            (now, finding_id),
        )
        if row["status"] != "fixed":
            _learn(f, con, row, now)
    else:
        outcome, status = "inconclusive", row["status"]
    db.event(con, row["ticket"], "redteam_verified", now, finding=finding_id, outcome=outcome)
    return {
        "finding": finding_id,
        "outcome": outcome,
        "still_works": outcome == "reproduced",
        "status": status,
        "results": [
            {"op": p["op"], "outcome": r["outcome"], "reason": r["reason"]}
            for p, r in zip(proofs, results, strict=True)
        ],
    }


def _learn(f: Factory, con, row, now: float) -> None:
    """A real flaw that was fixed becomes a lesson for the repo: pending, so a person decides whether it is served.
    It names the kind of check that was missing, never how the flaw was proven."""
    c = con.execute("SELECT target, plants FROM redteam_campaigns WHERE id = ?", (row["campaign"],)).fetchone()
    if c is None or c["plants"]:
        return
    kind = _family_name(json.loads(row["ops_json"]).get("route", ""))
    text = (
        f"Every operation that takes the id of {kind} must check that the caller has access to that record, and test "
        f"it with a user who has none. {row['cwe'] or 'This'} was found and fixed here once."
    )
    lid, created = Lessons(con, f.spec.lessons).add(
        text, "implement", now, repo=c["target"], source_ticket=row["ticket"], why=f"security finding {row['id']}"
    )
    if created:
        db.event(con, row["ticket"], "security_lesson", now, lesson=lid, finding=row["id"])


def _family_name(route: str) -> str:
    """/api/tasks/{task_id}/comments -> "a tasks record": what the id in a route names."""
    parts = [p for p in route.split("/") if p]
    named = [a for a, b in zip(parts, parts[1:], strict=False) if b.startswith("{")]
    return f"a {named[-1]} record" if named else "a record"


def _verify_legacy(con, staging: Staging, row, out: Path) -> dict:
    """A finding from before proofs existed: its recorded chain.py is replayed. A failed replay cannot tell a fixed
    flaw from a broken setup, so it is reported as inconclusive and the status is left alone."""
    try:
        staging.prepare([])
        works, log = staging.replay(out, "chain.py")
    finally:
        staging.teardown()
    status = ("regressed" if row["status"] == "fixed" else row["status"]) if works else row["status"]
    con.execute("UPDATE redteam_findings SET status = ? WHERE id = ?", (status, row["id"]))
    outcome = "reproduced" if works else "inconclusive"
    return {"finding": row["id"], "outcome": outcome, "still_works": works, "status": status, "log": log[-800:]}
