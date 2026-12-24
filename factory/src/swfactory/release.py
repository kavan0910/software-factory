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

import json
import subprocess
import time

from swf_records.parts import Live, StagingError
from swf_records.releases import curl, over_budget

from . import db, release_part
from . import flags as feature_flags
from .profile import load_profile
from .schemas import Postmortem


class ReleaseHandlers:
    """Mixed into the Orchestrator (needs: f, con, clock, tracker, workspace, post, transition, set_flags, ticket,
    agent, repo_spec, run_dir, notify)."""

    @property
    def staging(self):
        """The release part; None when it is off (release_part.py)."""
        return release_part.part(self.f)

    def _instance(self, row) -> Live:
        logs = ""
        if row["staging"] == "local":
            logs = str(self.workspace.root / "work" / f"release-{row['id']}.log")
        return Live(row["ref"], row["port"] or 0, logs)

    def stable(self, repo: str):
        return self.con.execute(
            "SELECT * FROM releases WHERE repo = ? AND status = 'released' ORDER BY id DESC LIMIT 1", (repo,)
        ).fetchone()

    def h_deploy(self, t) -> None:
        if self.staging is None:  # turned off while this ticket waited
            return self.transition(t, "monitor", "no_release_config", why="this factory puts no releases up")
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
            inst = self.staging.start(rid, path, prof, env)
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
            logs = self.staging.logs(self._instance(rel)) if rel["ref"] and self.staging else ""
            self.incident_for_rollback(t, rel, ev, logs)
            return self.transition(self.ticket(t.key), "done", "rolled_back", why="; ".join(ev.get("breach", [])))
        if self.staging is None:
            return self.transition(self.ticket(t.key), "escalated", why="this factory has no release part to judge it")
        if rel is None or rel["status"] != "canary":
            return self.transition(self.ticket(t.key), "escalated", why="no canary release to judge")
        spec = self.f.spec.release
        repo = self.repo_spec(t)
        prof = load_profile(self.workspace.root / "work" / f"release-{rel['id']}", repo.profile).release
        inst = self._instance(rel)
        res = self.staging.canary(inst, prof, spec.journeys, tag=f"r{rel['id']}-", budget=spec.error_budget)
        breach = over_budget(res, spec.error_budget, spec.p95_ms)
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
    staging = release_part.part(f)
    if staging is None:
        raise StagingError("this factory has no release part (subsystems.release)")
    sha = workspace.head_of(repo.url, repo.default_branch)
    stamp = int(time.time())
    out: dict = {"sha": sha, "plant": plant, "staging": staging.kind}
    started: list[Live] = []
    try:
        base_path = workspace.detached(repo.url, sha, f"release-drill-{stamp}-stable")
        prof = load_profile(base_path, repo.profile).release
        if prof is None:
            raise StagingError(f"{repo_name} declares no release in its profile")
        stable = staging.start(900000 + stamp % 10000, base_path, prof, {})
        started.append(stable)
        out["stable"] = staging.canary(stable, prof, journeys or spec.journeys, tag="s")
        can_path = workspace.detached(repo.url, sha, f"release-drill-{stamp}-canary")
        if plant:
            d = yaml.safe_load((f.root / "release" / "plants" / f"{plant}.yaml").read_text())
            Workspace.apply(can_path, [Edit.model_validate(e) for e in d["edits"]], [], True)
        canary = staging.start(910000 + stamp % 10000, can_path, prof, {})
        started.append(canary)
        res = staging.canary(canary, prof, journeys or spec.journeys, tag="c", budget=spec.error_budget)
        breach = over_budget(res, spec.error_budget, spec.p95_ms)
        out["canary"] = {**res, "breach": breach, "logs": staging.logs(canary)[-1500:]}
        if breach:
            staging.stop(canary)
            started.remove(canary)
            out["decision"] = "rolled back"
            out["after_rollback"] = staging.canary(stable, prof, 3, tag="a")  # staging still serves stable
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
