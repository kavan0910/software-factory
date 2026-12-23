"""Release and incident lanes (Phase 10, R6.3).

    merged -> deploy -> canary -> released -> monitor            (healthy)
                        canary -> done  (rolled back; an incident is open, its hot-fix ticket is filed)

deploy: main at the merge is checked out and started on staging (a Docker image per release on 127.0.0.1, or a
local process for repos without Docker) beside the stable release. canary: the repo's declared journeys run against
it, `release.journeys` times; a share of 5xx (or unanswered) requests above `release.error_budget`, or a p95 above
`release.p95_ms`, rolls back: the canary is stopped and staging stays on the stable release. A rollback raises an
alert (the Sentry stand-in, when Sentry is local), opens an incident and files a hot-fix ticket with the failing
requests as curl commands and the server's log tail. The hot-fix asks no questions and its spec and plan are
pre-approved (the PR review stays the gate), under a smaller budget. When the hot-fix is released, the incident is
resolved (MTTR = resolved - opened) and the Lead writes a postmortem.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import db
from . import flags as feature_flags
from .config import ReleaseSpec
from .profile import ReleaseProfile, load_profile
from .schemas import Postmortem


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Instance:
    ref: str
    port: int
    logs: str = ""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class StagingError(RuntimeError):
    pass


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


class LocalStaging:
    """A release as a local process (repos with `release.start`). Logs go to a file next to the checkout."""

    kind = "local"

    def start(
        self, rid: int, path: Path, prof: ReleaseProfile, factory_root: Path, env: dict[str, str] | None = None
    ) -> Instance:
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
        inst = Instance(str(p.pid), port, str(log))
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

    def stop(self, inst: Instance) -> None:
        try:
            pid = int(inst.ref)
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, ValueError, PermissionError):
            return
        end = time.monotonic() + 5
        while time.monotonic() < end and not self._reap(pid):
            time.sleep(0.05)

    def alive(self, inst: Instance) -> bool:
        try:
            return not self._reap(int(inst.ref))
        except ValueError:
            return False

    def logs(self, inst: Instance, n: int = 60) -> str:
        p = Path(inst.logs) if inst.logs else None
        return "\n".join(p.read_text(errors="replace").splitlines()[-n:]) if p and p.exists() else ""


STAGING_NET = "factory-staging-net"  # --internal: a release has no route out
FORWARDER_IMAGE = "factory-sandbox:0.1.0"  # already built for the sandbox; only python3 is used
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


class DockerStaging:
    """A release as a container from an image built from the release's checkout, on 127.0.0.1 only, read-only,
    no capabilities, 1 CPU / 1 GB."""

    kind = "docker"

    def __init__(self, ns: str = ""):
        # Release ids restart at 1 in every instance's state DB, so container and image names carry the instance:
        # without it, a demo instance's deploy removed another instance's live staging container of the same id.
        self.ns = ns

    def _name(self, rid: int) -> str:
        return f"{self.ns}-{rid}" if self.ns else str(rid)

    def _sh(self, *args: str, timeout: int = 1200, check: bool = True) -> subprocess.CompletedProcess:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if check and p.returncode != 0:
            raise StagingError(f"{' '.join(args[:3])} failed: {(p.stderr or p.stdout)[-800:]}")
        return p

    def start(
        self, rid: int, path: Path, prof: ReleaseProfile, factory_root: Path, env: dict[str, str] | None = None
    ) -> Instance:
        d = prof.docker
        if d is None:
            raise StagingError("the repo profile's release has no `docker` section for docker staging")
        dockerfile = factory_root / d.dockerfile[8:] if d.dockerfile.startswith("factory:") else path / d.dockerfile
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
        self._forwarder(name, port, d.port)
        inst = Instance(name, port)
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
            FORWARDER_IMAGE, "python3", "-c", FORWARDER.replace("{target}", name).replace("{port}", str(app_port)),
        )  # fmt: skip
        self._sh("docker", "network", "connect", STAGING_NET, f"{name}-fwd")

    def stop(self, inst: Instance) -> None:
        self._sh("docker", "rm", "-f", inst.ref, f"{inst.ref}-fwd", check=False, timeout=60)
        self._sh(
            "docker", "image", "rm", "-f", f"factory-release:{inst.ref.removeprefix('factory-release-')}", check=False
        )

    def alive(self, inst: Instance) -> bool:
        p = self._sh("docker", "inspect", "-f", "{{.State.Running}}", inst.ref, check=False, timeout=30)
        return p.stdout.strip() == "true"

    def logs(self, inst: Instance, n: int = 60) -> str:
        p = self._sh("docker", "logs", "--tail", str(n), inst.ref, check=False, timeout=30)
        return (p.stdout + p.stderr)[-6000:]


def instance_ns(f) -> str:
    """A short, stable id for this factory instance (its state DB), used to namespace shared Docker names."""
    import hashlib

    return hashlib.sha1(str(f.path(f.spec.paths.state_db).resolve()).encode()).hexdigest()[:8]


def make_staging(kind: str, ns: str = ""):
    return DockerStaging(ns) if kind == "docker" else LocalStaging()


# ---------------------------------------------------------------- the canary


def _fill(x, vars: dict):
    if isinstance(x, str):
        for k, v in vars.items():
            x = x.replace("{" + k + "}", str(v))
        return x
    if isinstance(x, dict):
        return {k: _fill(v, vars) for k, v in x.items()}
    if isinstance(x, list):
        return [_fill(v, vars) for v in x]
    return x


def _step(raw) -> dict:
    if isinstance(raw, str):
        method, _, path = raw.partition(" ")
        return {"method": method.upper(), "path": path} if path else {"method": "GET", "path": raw}
    return {"method": "GET", **raw}


def over_budget(res: dict, spec: ReleaseSpec) -> list[str]:
    """Why a canary run is a breach, in words; empty when it stayed inside both budgets."""
    breach = []
    if res["error_rate"] > spec.error_budget:
        breach.append(f"{res['error_rate']:.1%} of {res['requests']} requests failed (budget {spec.error_budget:.1%})")
    if res["p95_ms"] > spec.p95_ms:
        breach.append(f"p95 {res['p95_ms']:.0f} ms (budget {spec.p95_ms:.0f} ms)")
    return breach


def run_canary(base_url: str, prof: ReleaseProfile, journeys: int, tag: str = "", budget: float | None = None) -> dict:
    """Send the declared journeys; count 5xx and unanswered requests as errors. With `budget`, stop as soon as the
    errors exceed what the budget allows for the whole canary (it can no longer hold), to limit the exposure."""
    lat, errors, failures, total = [], 0, [], 0
    steps = [_step(s) for s in prof.traffic] or [{"method": "GET", "path": prof.health}]
    allowed = None if budget is None else budget * journeys * len(steps)
    stopped_early = False
    with httpx.Client(base_url=base_url, timeout=10) as c:
        for n in range(journeys):
            if allowed is not None and errors > allowed:
                stopped_early = True
                break
            vars = {"n": f"{tag}{n}{int(time.time() * 1000) % 100000}"}
            for st in steps:
                method, path = st["method"], _fill(st["path"], vars)
                headers = {"Authorization": f"Bearer {vars['token']}"} if st.get("auth") and "token" in vars else {}
                body = _fill(st.get("json"), vars)
                total += 1
                t0 = time.monotonic()
                try:
                    r = c.request(method, path, json=body, headers=headers)
                    status, text = r.status_code, r.text[:300]
                except httpx.HTTPError as e:
                    status, text = 0, f"{type(e).__name__}: {e}"[:300]
                lat.append((time.monotonic() - t0) * 1000)
                if status == 0 or status >= 500:
                    errors += 1
                    if len(failures) < 5:
                        failures.append({"method": method, "path": path, "status": status, "body": text, "json": body})
                    break  # the rest of this journey depends on this step
                for k, field in (st.get("save") or {}).items():
                    with contextlib.suppress(ValueError, KeyError, TypeError):
                        vars[k] = r.json()[field]
    lat.sort()
    p95 = lat[max(0, int(len(lat) * 0.95) - 1)] if lat else 0.0
    return {
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else 1.0,
        "p95_ms": round(p95, 1),
        "failures": failures,
        "stopped_early": stopped_early,
        "planned": journeys * len(steps),
    }


def curl(base: str, f: dict) -> str:
    data = f" -H 'Content-Type: application/json' -d '{json.dumps(f['json'])}'" if f.get("json") is not None else ""
    return f"curl -s -X {f['method']} '{base}{f['path']}'{data}   # -> {f['status'] or 'no answer'}"


# ---------------------------------------------------------------- the handlers


class ReleaseHandlers:
    """Mixed into the Orchestrator (needs: f, con, clock, tracker, workspace, post, transition, set_flags, ticket,
    agent, repo_spec, run_dir, notify)."""

    @property
    def staging(self):
        if getattr(self, "_staging", None) is None:
            self._staging = make_staging(self.f.spec.release.staging, instance_ns(self.f))
        return self._staging

    def _instance(self, row) -> Instance:
        logs = ""
        if row["staging"] == "local":
            logs = str(self.workspace.root / "work" / f"release-{row['id']}.log")
        return Instance(row["ref"], row["port"] or 0, logs)

    def stable(self, repo: str):
        return self.con.execute(
            "SELECT * FROM releases WHERE repo = ? AND status = 'released' ORDER BY id DESC LIMIT 1", (repo,)
        ).fetchone()

    def h_deploy(self, t) -> None:
        repo = self.repo_spec(t)
        now = self.clock()
        # One release at a time per repo, in merge order (REL-1): a canary must measure one known change.
        busy = self.con.execute(
            "SELECT id, ticket FROM releases WHERE repo = ? AND status IN ('deploying', 'canary') AND ticket != ?"
            " AND ticket IN (SELECT key FROM tickets WHERE state IN ('deploy', 'canary'))",
            (t.repo, t.key),
        ).fetchone()
        if busy:
            return None  # waits in deploy; the runner retries next tick
        sha = t.flags.get("merge_sha")
        if not sha:  # a host that could not report the merge commit: fall back to main now, and say so
            sha = self.workspace.head_of(repo.url, repo.default_branch)
            db.event(self.con, t.key, "merge_sha_unknown", now, deployed=sha)
        stable = self.stable(t.repo)
        if stable and stable["sha"] != sha and self.workspace.is_ancestor(repo.url, sha, stable["sha"]):
            # A later merge was released first and already contains this change: never roll staging back to it.
            db.event(self.con, t.key, "release_included", now, release=stable["id"], sha=sha)
            feature_flags.start(self, t)
            return self.transition(
                self.ticket(t.key),
                "monitor",
                "included",
                why=f"already in release {stable['id']} ({stable['sha'][:8]})",
            )
        cur = self.con.execute(
            "INSERT INTO releases (ticket, repo, sha, status, staging, started_at) VALUES (?, ?, ?, 'deploying', ?, ?)",
            (t.key, t.repo, sha, self.staging.kind, now),
        )
        rid = cur.lastrowid
        path = self.workspace.detached(repo.url, sha, f"release-{rid}")
        profile = load_profile(path, repo.profile)
        prof = profile.release
        if prof is None:
            self.con.execute("UPDATE releases SET status = 'skipped', decided_at = ? WHERE id = ?", (now, rid))
            return self.transition(
                self.ticket(t.key), "monitor", "no_release_config", why="the repo declares no release"
            )
        try:
            env = feature_flags.release_env(self.con, t.repo, profile)
            inst = self.staging.start(rid, path, prof, self.f.root, env)
        except StagingError as e:
            self.con.execute(
                "UPDATE releases SET status = 'failed', decided_at = ?, canary_json = ? WHERE id = ?",
                (self.clock(), json.dumps({"error": str(e)[-1500:]}), rid),
            )
            db.event(self.con, t.key, "deploy_failed", self.clock(), release=rid, error=str(e)[-500:])
            self.post(
                t,
                f"deploy-failed:{rid}",
                f"Escalated: release {rid} ({sha[:8]}) did not start on staging. {str(e)[-300:]}",
                mention=False,
            )
            return self.transition(self.ticket(t.key), "escalated", why="deploy failed on staging")
        self.con.execute(
            "UPDATE releases SET status = 'canary', ref = ?, port = ? WHERE id = ?", (inst.ref, inst.port, rid)
        )
        db.event(self.con, t.key, "deployed", self.clock(), release=rid, sha=sha, staging=self.staging.kind)
        self.set_flags(t, release=rid)
        self.transition(self.ticket(t.key), "canary", why=f"release {rid} ({sha[:8]}) on staging")

    def h_canary(self, t) -> None:
        rel = self.con.execute("SELECT * FROM releases WHERE id = ?", (t.flags.get("release"),)).fetchone()
        if rel is not None and rel["status"] == "released":  # decided before a crash: finish the move
            feature_flags.start(self, t)
            return self.transition(self.ticket(t.key), "released", "healthy", why="canary healthy (resumed)")
        if rel is not None and rel["status"] == "rolled_back":
            ev = json.loads(rel["canary_json"])
            self.incident_for_rollback(t, rel, ev, self.staging.logs(self._instance(rel)) if rel["ref"] else "")
            return self.transition(self.ticket(t.key), "done", "rolled_back", why="; ".join(ev.get("breach", [])))
        if rel is None or rel["status"] != "canary":
            return self.transition(self.ticket(t.key), "escalated", why="no canary release to judge")
        spec = self.f.spec.release
        repo = self.repo_spec(t)
        prof = load_profile(self.workspace.root / "work" / f"release-{rel['id']}", repo.profile).release
        inst = self._instance(rel)
        res = run_canary(inst.url, prof, spec.journeys, tag=f"r{rel['id']}-", budget=spec.error_budget)
        breach = over_budget(res, spec)
        now = self.clock()
        logs = self.staging.logs(inst)
        self.con.execute(
            "UPDATE releases SET requests = ?, errors = ?, error_rate = ?, p95_ms = ?, canary_json = ?,"
            " decided_at = ?, status = ? WHERE id = ?",
            (
                res["requests"],
                res["errors"],
                res["error_rate"],
                res["p95_ms"],
                json.dumps({**res, "breach": breach}),
                now,
                "rolled_back" if breach else "released",
                rel["id"],
            ),
        )
        if not breach:
            old = self.con.execute(
                "SELECT * FROM releases WHERE repo = ? AND status = 'released' AND id != ?", (t.repo, rel["id"])
            ).fetchall()
            for o in old:  # the canary is the new stable release
                self.staging.stop(self._instance(o))
                self.con.execute("UPDATE releases SET status = 'superseded' WHERE id = ?", (o["id"],))
            db.event(self.con, t.key, "released", now, release=rel["id"], sha=rel["sha"], **res)
            self.post(
                t,
                f"released:{rel['id']}",
                f"Released {rel['sha'][:8]} to staging: {res['requests']} canary requests, "
                f"{res['error_rate']:.1%} errors, p95 {res['p95_ms']:.0f} ms (budget "
                f"{spec.error_budget:.0%}, {spec.p95_ms:.0f} ms).",
                mention=False,
            )
            feature_flags.start(self, t)  # it shipped switched off; from here it is turned on in steps
            if t.flags.get("incident"):
                self.resolve_incident(self.ticket(t.key), t.flags["incident"])
            return self.transition(
                self.ticket(t.key), "released", "healthy", why=f"canary healthy ({res['requests']} req)"
            )
        # Rollback: stop the canary; staging stays on (or returns to) the stable release.
        self.staging.stop(inst)
        stable = self.stable(t.repo)
        back = f"stable release {stable['id']} ({stable['sha'][:8]})" if stable else "no stable release yet"
        db.event(self.con, t.key, "rolled_back", now, release=rel["id"], breach=breach, **res)
        self.set_flags(t, rolled_back=now)
        iid, note = self.incident_for_rollback(self.ticket(t.key), rel, {**res, "breach": breach}, logs)
        early = f" (stopped after {res['requests']} of {res['planned']} requests)" if res.get("stopped_early") else ""
        self.post(
            t,
            f"rolled-back:{rel['id']}",
            f"Rolled back release {rel['id']} ({rel['sha'][:8]}): {'; '.join(breach)}{early}. Staging is on {back}. "
            f"{note}",
            mention=False,
        )
        if self.notify:
            self.notify(f"Factory: release rolled back ({t.key})", "; ".join(breach), ticket=t.key)
        return self.transition(self.ticket(t.key), "done", "rolled_back", why="; ".join(breach))

    def h_released(self, t) -> None:
        rel = self.con.execute("SELECT * FROM releases WHERE id = ?", (t.flags.get("release"),)).fetchone()
        note = (
            [
                f"# Release {rel['id']}: {t.key} {t.title}",
                "",
                f"Commit {rel['sha']}, released to staging.",
                f"Canary: {rel['requests']} requests, {rel['error_rate']:.1%} errors, p95 {rel['p95_ms']:.0f} ms.",
                "",
                t.flags.get("change_summary", ""),
            ]
            if rel
            else [f"# {t.key}"]
        )
        (self.run_dir(t) / "release-note.md").write_text("\n".join(note).strip() + "\n")
        self.transition(self.ticket(t.key), "monitor", why="released: watching for reverts")

    @staticmethod
    def _title(res: dict) -> str:
        f = res["failures"][0] if res["failures"] else None
        if not f:
            return f"Canary p95 {res['p95_ms']:.0f} ms over budget"
        return f"{f['status'] or 'No answer'} on {f['method']} {f['path'].split('?')[0]}"[:120]

    # ---------------------------------------------------------------- incidents

    def incident_for_rollback(self, t, rel, res: dict, logs: str) -> tuple[int, str]:
        """One incident per failure: a rollback whose failure matches an unresolved incident (the bad commit is still
        on main, so the next release fails the same way) is recorded on it, not filed again. A new hot-fix is filed
        only when there is none, or the current one ended without landing (e.g. its own canary failed)."""
        title = self._title(res)
        known = self.con.execute(
            "SELECT i.* FROM incidents i LEFT JOIN releases r ON r.id = i.release_id WHERE i.status != 'resolved'"
            " AND i.title = ? AND (r.repo = ? OR r.repo IS NULL) ORDER BY i.id LIMIT 1",
            (title, t.repo),
        ).fetchone()
        if known is None:
            known = self.con.execute("SELECT * FROM incidents WHERE release_id = ?", (rel["id"],)).fetchone()
        evidence = {
            "breach": res.get("breach", []),
            "failures": res.get("failures", []),
            "logs": logs[-4000:],
            "repro": [curl("$STAGING", f) for f in res.get("failures", [])],
            **({"mitigation": res["mitigation"]} if res.get("mitigation") else {}),
            **{k: res.get(k) for k in ("requests", "errors", "error_rate", "p95_ms", "stopped_early", "planned")},
        }
        if known is None:
            iid = self.open_incident(
                source="canary", title=title, cause=t, release=rel, evidence=evidence, mitigated=True
            )
            return iid, f"Incident #{iid} is open and a hot-fix ticket was filed."
        iid = known["id"]
        db.event(self.con, t.key, "incident_recurred", self.clock(), incident=iid, release=rel["id"])
        fix = known["hotfix_ticket"]
        row = (
            self.con.execute("SELECT state, flags_json FROM tickets WHERE key = ?", (fix,)).fetchone() if fix else None
        )
        if fix and row is None:  # filed, not picked up yet: it is still the fix
            return iid, f"This is known incident #{iid}; its fix is {fix}."
        ended = row is not None and (
            row["state"] in ("rejected", "escalated")
            or (row["state"] == "done" and json.loads(row["flags_json"] or "{}").get("rolled_back"))
        )
        if fix and not ended:
            return iid, f"This is known incident #{iid}; its fix is {fix}."
        self.file_hotfix(iid, title, t, rel, evidence, mitigated=True)
        return iid, f"Known incident #{iid}: its last fix did not land, so a new hot-fix ticket was filed."

    def open_incident(self, *, source: str, title: str, cause, release, evidence: dict, mitigated: bool) -> int:
        from .sentry import LocalSentry

        now = self.clock()
        sentry_id = None
        if self.f.spec.sentry.kind == "local":  # the alert, in the stand-in (a real Sentry would raise it itself)
            culprit = evidence["failures"][0]["path"] if evidence.get("failures") else "canary"
            sentry_id = str(
                LocalSentry(self.con, self.f.spec.sentry.project, self.clock).add(
                    title, culprit, level="fatal", count=evidence.get("errors", 1) or 1
                )
            )
        cur = self.con.execute(
            "INSERT INTO incidents (title, source, release_id, cause_ticket, sentry_id, status, opened_at,"
            " mitigated_at, evidence_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                source,
                release["id"] if release else None,
                cause.key if cause else None,
                sentry_id,
                "mitigated" if mitigated else "open",
                now,
                now if mitigated else None,
                json.dumps(evidence),
            ),
        )
        iid = cur.lastrowid
        db.event(
            self.con, cause.key if cause else None, "incident_opened", now, incident=iid, source=source, title=title
        )
        self.file_hotfix(iid, title, cause, release, evidence, mitigated)
        return iid

    def file_hotfix(self, iid: int, title: str, cause, release, evidence: dict, mitigated: bool) -> str:
        lines = [
            f"Incident #{iid}: {title}.",
            f"Caused by {cause.key} ({cause.title}), release {release['id']} at {release['sha'][:8]}."
            if cause and release
            else "",
            evidence.get("mitigation", "Staging was rolled back to the stable release.") if mitigated else "",
            "",
            "Breach: " + "; ".join(evidence.get("breach", [])),
            "",
            "Reproduce against a staging release (replace $STAGING with its URL):",
            *evidence.get("repro", []),
            "",
            "Server log tail:",
            (evidence.get("logs") or "(none)")[-2500:],
            "",
            "Fixed means these requests stop failing and a test covers the case.",
        ]
        project = cause.key.split("-")[0] if cause else self.f.spec.tracker.projects[0]
        issue = self.tracker.create(
            project,
            f"Hot-fix: {title}"[:120],
            "\n".join(lines),
            cause.creator if cause else "on-call",
            "Bug",
            assignee=self.f.spec.tracker.bot,
            priority="critical",
        )
        self.con.execute("UPDATE incidents SET hotfix_ticket = ? WHERE id = ?", (issue.key, iid))
        db.set_control(self.con, f"source:{issue.key}", "incident")
        db.event(self.con, issue.key, "hotfix_filed", self.clock(), incident=iid)
        return issue.key

    def resolve_incident(self, t, iid: int) -> None:
        from .sentry import LocalSentry

        inc = self.con.execute("SELECT * FROM incidents WHERE id = ?", (iid,)).fetchone()
        if inc is None or inc["status"] == "resolved":
            return
        now = self.clock()
        self.con.execute("UPDATE incidents SET status = 'resolved', resolved_at = ? WHERE id = ?", (now, iid))
        if inc["sentry_id"] and self.f.spec.sentry.kind == "local":
            LocalSentry(self.con, self.f.spec.sentry.project, self.clock).resolve(
                inc["sentry_id"], by=f"{t.key} released"
            )
        mttr_h = (now - inc["opened_at"]) / 3600
        db.event(self.con, t.key, "incident_resolved", now, incident=iid, mttr_h=round(mttr_h, 3))
        timeline = [
            {"at": e["at"], "ticket": e["ticket"], "what": e["kind"]}
            for e in self.con.execute(
                "SELECT ticket, kind, at FROM events WHERE ticket IN (?, ?) AND kind IN ('rolled_back', 'deployed',"
                " 'released', 'incident_opened', 'agent_run') AND at >= ? ORDER BY id",
                (inc["cause_ticket"] or "", t.key, inc["opened_at"] - 86400),
            )
            if e["kind"] != "agent_run"
        ]
        try:
            pm: Postmortem = self.agent(
                t,
                "lead",
                "postmortem",
                {
                    "incident": {
                        k: inc[k] for k in ("id", "title", "source", "cause_ticket", "opened_at", "mitigated_at")
                    },
                    "evidence": json.loads(inc["evidence_json"]),
                    "timeline": timeline,
                    "fix": t.flags.get("change_summary", ""),
                    "mttr_h": round(mttr_h, 3),
                },
            )
            md = self._postmortem_md(inc, pm, mttr_h, now)
        except Exception as e:  # a failed postmortem is recorded; it must not hold the release
            db.event(self.con, t.key, "postmortem_error", now, error=f"{type(e).__name__}: {e}")
            md = f"# Postmortem: incident #{iid}\n\n(The Lead's postmortem failed: {e})\n"
        out = self.f.path(self.f.spec.paths.runs) / "incidents" / str(iid)
        out.mkdir(parents=True, exist_ok=True)
        (out / "postmortem.md").write_text(md)
        from . import artifacts as A

        A.save(self.con, t.key, "postmortem", md, now)
        (self.run_dir(t) / "postmortem.md").write_text(md)
        self.con.execute("UPDATE incidents SET postmortem = ? WHERE id = ?", (str(out / "postmortem.md"), iid))
        self.post(
            t,
            f"incident-resolved:{iid}",
            f"Incident #{iid} resolved by this release: {mttr_h * 60:.0f} min from alert to fix on staging. "
            "The postmortem is in the run's artifacts.",
            mention=False,
        )

    @staticmethod
    def _postmortem_md(inc, pm: Postmortem, mttr_h: float, now: float) -> str:
        def ts(x):
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(x)) if x else "-"

        def bullets(xs):
            return "\n".join(f"- {x}" for x in xs) or "- (none)"

        return (
            f"# Postmortem: incident #{inc['id']}: {inc['title']}\n\n{pm.summary}\n\n"
            f"| Opened | Mitigated (rollback) | Resolved | MTTR |\n|---|---|---|---|\n"
            f"| {ts(inc['opened_at'])} | {ts(inc['mitigated_at'])} | {ts(now)} | {mttr_h * 60:.0f} min |\n\n"
            f"## Impact\n\n{pm.impact}\n\n## Root cause\n\n{pm.root_cause}\n\n"
            f"## What went well\n\n{bullets(pm.what_went_well)}\n\n## What went wrong\n\n{bullets(pm.what_went_wrong)}"
            f"\n\n## Actions\n\n{bullets(pm.actions)}\n"
        )


def exercise(f, workspace, plant: str | None = None, journeys: int | None = None) -> dict:
    """A canary drill on staging: main as the stable release, then main (+ a planted defect from release/plants/)
    as the canary; a breach rolls back to stable. Throwaway checkouts and containers; nothing is filed."""
    import yaml

    from .schemas import Edit
    from .workspace import Workspace

    repo_name = next(iter(f.spec.repos))
    repo = f.spec.repos[repo_name]
    spec = f.spec.release
    staging = make_staging(spec.staging, instance_ns(f))
    sha = workspace.head_of(repo.url, repo.default_branch)
    stamp = int(time.time())
    out: dict = {"sha": sha, "plant": plant, "staging": staging.kind}
    started: list[Instance] = []
    try:
        base_path = workspace.detached(repo.url, sha, f"release-drill-{stamp}-stable")
        prof = load_profile(base_path, repo.profile).release
        if prof is None:
            raise StagingError(f"{repo_name} declares no release in its profile")
        stable = staging.start(900000 + stamp % 10000, base_path, prof, f.root)
        started.append(stable)
        out["stable"] = run_canary(stable.url, prof, journeys or spec.journeys, tag="s")
        can_path = workspace.detached(repo.url, sha, f"release-drill-{stamp}-canary")
        if plant:
            d = yaml.safe_load((f.root / "release" / "plants" / f"{plant}.yaml").read_text())
            Workspace.apply(can_path, [Edit.model_validate(e) for e in d["edits"]], [], True)
        canary = staging.start(910000 + stamp % 10000, can_path, prof, f.root)
        started.append(canary)
        res = run_canary(canary.url, prof, journeys or spec.journeys, tag="c", budget=spec.error_budget)
        breach = over_budget(res, spec)
        out["canary"] = {**res, "breach": breach, "logs": staging.logs(canary)[-1500:]}
        if breach:
            staging.stop(canary)
            started.remove(canary)
            out["decision"] = "rolled back"
            out["after_rollback"] = run_canary(stable.url, prof, 3, tag="a")  # staging still serves stable
        else:
            out["decision"] = "released"
    finally:
        for inst in started:
            staging.stop(inst)
        for suffix in ("stable", "canary"):
            p = workspace.root / "work" / f"release-drill-{stamp}-{suffix}"
            if p.exists():
                subprocess.run(
                    ["git", "worktree", "remove", "--force", str(p)],
                    cwd=workspace.clone_dir(repo.url),
                    capture_output=True,
                )
    d = f.path(f.spec.paths.runs) / "releases"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"drill-{stamp}.json").write_text(json.dumps(out, indent=2, default=str))
    return out
