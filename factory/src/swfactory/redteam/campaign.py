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
5. Triage and file: the triage agent writes severity, impact, CWE and fix; a verified finding becomes a bug in the
   tracker (Critical when the chain reads and writes another user's data), with a macOS notification. A campaign
   with a plant is an exercise: its bug is filed but not assigned to the Factory Bot (the real code is fine).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml

from .. import db
from ..config import Factory
from ..harness import HarnessContext, run_agent
from ..schemas import Edit, ExploitPlan, ReconReport, TriageReport
from ..workspace import Workspace
from . import generate, probes, steps

PROBES = Path(probes.__file__)
STEPS = Path(steps.__file__)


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

    def recon(self, out: Path) -> dict: ...

    def attack(self, out: Path, campaign: str, plan: list[str]) -> dict: ...

    def replay(self, out: Path, script: str, control: bool = False) -> tuple[bool, str]: ...

    def prove(self, out: Path, proof: dict, *, control: bool = False, fresh: bool = False) -> dict: ...

    def teardown(self) -> None: ...


# ---------------------------------------------------------------------------------------------------- docker


def _sh(*args: str, timeout: int = 900, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])} failed: {(p.stderr or p.stdout).strip()[-1500:]}")
    return p


class DockerStaging:
    """The real replica: target and toolbox containers on an internal network (no route out)."""

    TOOLBOX = "factory-redteam-toolbox:0.1"

    def __init__(self, f: Factory, workspace: Workspace, campaign: str, scope: dict):
        self.f, self.ws, self.c, self.scope = f, workspace, campaign, scope
        self.net = f"rt-{campaign}"
        self.app = f"rt-{campaign}-app"
        self.images: dict[str, str] = {}
        self.keys: list[str] = []

    def _build_target(self, label: str, plants: list[Plant]) -> str:
        repo = self.f.spec.repos[self.scope["repo"]]
        key = f"redteam-{self.c}-{label}"
        path = self.ws.checkout(key, repo.url, repo.default_branch, branch=f"redteam/{self.c}-{label}")
        self.keys.append(key)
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

    def _start(self, label: str) -> None:
        _sh("docker", "rm", "-f", self.app, check=False)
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

    def recon(self, out: Path) -> dict:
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
        name = f"proof-{hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()[:12]}"
        (out / f"{name}.json").write_text(json.dumps(proof, indent=2))
        p = self._toolbox(
            out,
            "python",
            "/rt/steps.py",
            "--base",
            "http://app:8000",
            "--scope",
            "/out/scope.json",
            "--proof",
            f"/out/{name}.json",
            "--out",
            f"/out/{name}.result.json",
        )
        result = out / f"{name}.result.json"
        if p.returncode != 0 or not result.exists():
            return {"outcome": steps.INCONCLUSIVE, "reason": (p.stderr or p.stdout)[-500:], "control_ok": False}
        return json.loads(result.read_text())

    def teardown(self) -> None:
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
    `control`. `on_prepare(plants)` lets the caller build them. Probes run in this process."""

    def __init__(self, target: str, control: str | None = None, on_prepare=None):
        self.target, self.control_url, self.on_prepare = target, control, on_prepare
        self.scope: dict = {}

    def prepare(self, plants: list[Plant]) -> None:
        if self.on_prepare:
            self.on_prepare(plants)

    def recon(self, out: Path) -> dict:
        import httpx

        with httpx.Client(base_url=self.target, timeout=10) as c:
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
        with httpx.Client(base_url=url, timeout=10) as c:
            return steps.run_proof(probes.Guard(c, self.scope), self.scope, proof)

    def teardown(self) -> None:
        pass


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
) -> dict:
    f, con = ctx.factory, ctx.con
    scope = load_scope(f)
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
        report: ReconReport = _agent(ctx, cid, "recon", {"operations": ops, "scope": _rules(scope)})
        plan_out: ExploitPlan = _agent(
            ctx,
            cid,
            "exploit",
            {
                "hypotheses": [h.model_dump() for h in report.hypotheses],
                "allowed_methods": scope["allowed_methods"],
                "scope": _rules(scope),
            },
        )
        known = {f"{o['method']} {o['path']}": o for o in ops}
        plan = [op for op in plan_out.probe_ops if op in known and op.split()[0] in scope["allowed_methods"]]
        dropped = sorted(set(plan_out.probe_ops) - set(plan))
        if dropped:
            db.event(con, None, "redteam_plan_dropped", time.time(), campaign=cid, ops=dropped)
        t0, requests, first, proven = time.time(), rec["requests"], None, {}
        for op in plan:
            proof = generate.access_control_proof(known[op], scope)
            if proof is None:  # phase 1 proves reads and changes by id; other shapes come with the attack packs
                db.event(con, None, "redteam_op_skipped", time.time(), campaign=cid, op=op)
                continue
            res = staging.prove(out, proof)
            requests += res.get("requests", 0)
            if res["outcome"] == steps.REPRODUCED:
                first = first if first is not None else round(time.time() - t0, 2)
                proven.setdefault((proof["class"], known[op]["path"]), []).append((proof, res))
        summary.update(operations=len(ops), probed=len(plan), requests=requests, first_compromise_s=first)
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


def _rules(scope: dict) -> dict:
    return {k: scope[k] for k in ("allowed_methods", "forbidden_paths", "max_requests") if k in scope}


def _agent(ctx: HarnessContext, cid: str, role: str, inputs: dict):
    out, _ = run_agent(ctx, ticket=cid, role=role, stage=role, inputs=inputs, budgeted=False)
    return out


def _impact(proof: dict) -> str:
    return "read" if proof["op"].split()[0] == "GET" else "write"


def _handle(
    ctx, tracker, staging, out: Path, cid: str, plants, loaded, klass: str, path: str, group, *, file: bool, notify
) -> dict:
    """One finding for one route: every operation proven on it, each re-run on a fresh target (it must reproduce
    again) and, for an exercise, on the unplanted build (it must not, or the flaw is not the plant's)."""
    con = ctx.con
    now = time.time()
    proofs = [p for p, _ in group]
    fresh = [staging.prove(out, p, fresh=True) for p in proofs]
    verified = all(r["outcome"] == steps.REPRODUCED for r in fresh)
    if loaded:
        on_control = [staging.prove(out, p, control=True) for p in proofs]
        control_clean = all(r["outcome"] == steps.BLOCKED for r in on_control)
    else:  # a real finding: the proof's own legitimate request is the control, on the same build
        on_control = []
        control_clean = all(r.get("control_ok") for r in fresh)
    confirmed = [{"op": p["op"], "impact": _impact(p)} for p in proofs]
    evidence = out / f"proofs-{_slug(path)}.json"  # what proved it, and how each re-run went: the audit trail
    evidence.write_text(
        json.dumps(
            [
                {"proof": p, "fresh": r, "unplanted": c}
                for p, r, c in zip(proofs, fresh, on_control or [None] * len(proofs), strict=True)
            ],
            indent=2,
        )
    )
    (out / f"verify-{_slug(path)}.txt").write_text(
        "".join(f"{p['op']}: fresh target {r['outcome']} ({r['reason']})\n" for p, r in zip(proofs, fresh, strict=True))
        + "".join(
            f"{p['op']}: unplanted build {r['outcome']} ({r['reason']})\n"
            for p, r in zip(proofs, on_control, strict=True)
        )
        if on_control  # a real finding has no unplanted build: its control is the proof's own request
        else ""
    )
    tri: TriageReport = _agent(
        ctx, cid, "triage", {"confirmed": confirmed, "route": path, "verified": verified, "plants": plants}
    )
    ops = sorted(c["op"] for c in confirmed)
    fp = fingerprint(plants, [path])
    dup = con.execute(
        "SELECT id, ticket FROM redteam_findings WHERE status = 'open' AND json_extract(ops_json, '$.fp') = ?", (fp,)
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


def _bug_body(cid, tri: TriageReport, path: str, confirmed, fresh, on_control, plants, evidence: Path) -> str:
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
        *[
            f"- {c['op']}: {c['impact']} as a user with no access: {r['outcome']}"
            for c, r in zip(confirmed, fresh, strict=True)
        ],
    ]
    if on_control:
        lines.append("")
        lines.append("Re-run on the unplanted build (each should be blocked):")
        lines += [f"- {c['op']}: {r['outcome']}" for c, r in zip(confirmed, on_control, strict=True)]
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
    if isinstance(staging, LocalStaging):
        staging.scope = json.loads((out / "scope.json").read_text())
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
