"""Security Lab phases 6 and 7: everything known about a repo's security in one place, a scoreboard that measures the
lab itself, and scans on a schedule or on request.

Open flaws are for administrators only, and a proof is never in this view: the operations and outcomes are enough to
decide with, and the proof itself is a working attack.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from . import db, source_review

STUCK_S = 2 * 3600  # a scan that has run this long died without saying so
WANTED = "security_scan_wanted"


def view(f, con, now: float) -> dict:
    return {
        "enabled": f.spec.security.enabled,
        "scan_every_h": f.spec.security.scan_every_h,
        "scanning": _running(con, now),
        "scan_wanted": bool(db.get_control(con, WANTED, "")),
        "repos": [source_review.summary(con, r) for r in f.spec.repos],
        "attacks": attacks(con),
        "source": [{k: v for k, v in r.items() if k not in ("fp", "quote")} for r in source_review.findings(con)],
        "checks": [
            dict(r)
            for r in con.execute(
                "SELECT ticket, repo, finding, op, kind, outcome, main_outcome, verdict, reason, at"
                " FROM security_checks"
                " ORDER BY id DESC LIMIT 60"
            )
        ],
        "scoreboard": scoreboard(f, con),
    }


def attacks(con) -> list[dict]:
    """What the red team reported. `proven`: the attack worked again when repeated, and not on a build that should be
    safe. Drills are marked: their flaw was planted, and the repo never had it."""
    out = []
    for r in con.execute(
        "SELECT f.*, c.plants, c.target FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        " WHERE f.status != 'duplicate' ORDER BY f.id DESC LIMIT 100"
    ):
        keep = ("id", "title", "severity", "cwe", "impact", "status", "ticket", "found_at", "fixed_at", "campaign")
        ops = json.loads(r["ops_json"]).get("ops", [])
        proven = r["status"] in ("open", "regressed", "fixed")
        about = {"repo": r["target"], "ops": ops, "drill": bool(r["plants"]), "proven": proven}
        out.append({**{k: r[k] for k in keep}, **about})
    return out


def goal(con, repo: str, severity: str) -> dict:
    """The standing goal "no open flaws": how many there are, and the ones nobody has made a ticket for yet. Titles
    and places only, since this goes into a model's input and a ticket."""
    bad = [s for s, n in source_review.RANK.items() if n >= source_review.RANK[severity]]
    marks = ",".join("?" * len(bad))
    proven = con.execute(
        "SELECT count(*) FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign WHERE c.target = ?"
        f" AND c.plants = '' AND f.status IN ('open', 'regressed') AND f.severity IN ({marks})",
        (repo, *bad),
    ).fetchone()[0]
    source = [r for r in source_review.findings(con, repo, ("open", "filed")) if r["severity"] in bad]
    return {
        "value": proven + len(source),
        "evidence": [
            {
                "signal": f"finding:{r['id']}",
                "title": r["title"],
                "detail": f"{r['severity']} {r['cwe']} in {r['file']}: {r['title']}. {r['fix']}"[:500],
            }
            for r in source
            if r["status"] == "open"
        ][:10],
    }


def filed_by_goal(con, signal: str, ticket: str) -> None:
    kind, _, fid = (signal or "").partition(":")
    if kind == "finding" and fid.isdigit():
        con.execute(
            "UPDATE source_findings SET status = 'filed', ticket = ? WHERE id = ? AND status = 'open'",
            (ticket, int(fid)),
        )


def scoreboard(f, con) -> dict:
    """How well the lab itself does. Every rate has the count behind it; no data is None, never 0%."""
    plants = {}
    for p in sorted((f.root / "security" / "plants").glob("*.yaml")):
        ran = con.execute(
            "SELECT id FROM redteam_campaigns WHERE status = 'done' AND ',' || plants || ',' LIKE ?",
            (f"%,{p.stem},%",),
        ).fetchall()
        caught = sum(
            con.execute(
                "SELECT count(*) FROM redteam_findings WHERE campaign = ? AND verified = 1 AND control_clean = 1",
                (c["id"],),
            ).fetchone()[0]
            > 0
            for c in ran
        )
        plants[p.stem] = {"drills": len(ran), "caught": caught}
    drills, caught = sum(p["drills"] for p in plants.values()), sum(p["caught"] for p in plants.values())

    sources = {}
    for r in con.execute(
        "SELECT source, sum(status = 'dismissed') AS dismissed, sum(status = 'filed') AS filed, count(*) AS total"
        " FROM source_findings WHERE status != 'rejected' GROUP BY source ORDER BY source"
    ):
        decided = r["dismissed"] + r["filed"]
        sources[r["source"]] = {
            "found": r["total"],
            "decided": decided,
            "false_alarm_rate": round(r["dismissed"] / decided, 3) if decided else None,
        }
    verdicts = {r[0]: r[1] for r in con.execute("SELECT verdict, count(*) FROM security_checks GROUP BY verdict")}
    fix = con.execute(
        "SELECT count(*), avg(f.fixed_at - f.found_at) FROM redteam_findings f JOIN redteam_campaigns c"
        " ON c.id = f.campaign WHERE f.fixed_at IS NOT NULL AND c.plants = '' AND f.status != 'duplicate'"
    ).fetchone()
    return {
        "plants": plants,
        "drills": drills,
        "detection_rate": round(caught / drills, 3) if drills else None,
        "sources": sources,
        "checks": {v: verdicts.get(v, 0) for v in ("pass", "block", "advice", "infra")},
        "real_flaws_fixed": fix[0],
        "avg_days_to_fix": round(fix[1] / 86400, 1) if fix[0] else None,
    }


# ------------------------------------------------------------------------------------------- scans: schedule, request


def _running(con, now: float) -> bool:
    return bool(
        con.execute(
            "SELECT 1 FROM source_scans WHERE status = 'running' AND started_at > ?", (now - STUCK_S,)
        ).fetchone()
    )


def request_scan(con, by: str) -> bool:
    """Ask the runner for a scanners-only scan. False when one is already asked for."""
    if db.get_control(con, WANTED, ""):
        return False
    db.set_control(con, WANTED, by)
    return True


def start_scan(f, repo: str, review: bool) -> subprocess.Popen:
    """In its own process: a scan takes minutes, and the line must not wait for it."""
    cmd = [sys.executable, "-m", "swfactory.cli", "--root", str(f.root), "security", "scan", "--repo", repo]
    cmd += ["--max-usd", str(f.spec.security.scan_max_usd)] if review else ["--no-review"]
    log = f.path(f.spec.paths.runs) / "security-scan.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(cmd, stdout=out, stderr=out, stdin=subprocess.DEVNULL, env=os.environ.copy())


def tick(orch, start=start_scan) -> str | None:
    """At most one scan at a time. A request runs the scanners; only the schedule can include the paid review, and only
    when factory.yaml says so. Returns the repo whose scan was started."""
    f, con, now, spec = orch.f, orch.con, orch.clock(), orch.f.spec.security
    proc = getattr(orch, "_scan_proc", None)
    if proc is not None and proc.poll() is None:
        return None
    con.execute(
        "UPDATE source_scans SET status = 'failed', ended_at = ? WHERE status = 'running' AND started_at <= ?",
        (now, now - STUCK_S),
    )
    if _running(con, now):
        return None
    queue = [r for r in db.get_control(con, "security_scan_queue", "").split(",") if r in f.spec.repos]
    if db.get_control(con, WANTED, ""):
        db.set_control(con, WANTED, "")
        queue = list(f.spec.repos)
    asked = bool(queue)
    if not queue and spec.scan_every_h:
        for repo in f.spec.repos:
            if now - float(db.get_control(con, f"security_scan_at:{repo}", "0") or 0) >= spec.scan_every_h * 3600:
                queue = [repo]
                break
    if not queue:
        return None
    repo, rest = queue[0], queue[1:]
    db.set_control(con, "security_scan_queue", ",".join(rest))
    db.set_control(con, f"security_scan_at:{repo}", str(now))
    review = spec.scan_review and not asked
    orch._scan_proc = start(f, repo, review)
    db.event(con, None, "source_scan_started", now, repo=repo, asked=asked, review=review)
    return repo
