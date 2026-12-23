"""Security Lab phases 6 and 7: everything known about a repo's security in one place, a scoreboard that measures the
lab itself, and scans on a schedule or on request.

Open flaws are for administrators only. The view never holds a proof: the operations and outcomes are enough to decide
with, and a proof is a working attack. An administrator can open one finding's proof in the console, which is recorded;
the MCP server and the assistant have no way to.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

from . import db, source_review
from .harness import HarnessContext, run_agent
from .redteam import surface

STUCK_S = 2 * 3600  # a scan that has run this long died without saying so
WANTED = "security_scan_wanted"


def view(f, con, now: float, repos: set[str] | None = None, keys: set[str] | None = None) -> dict:
    """What the Security Lab knows. `repos`: only these (a person sees their projects' repos). `keys`: the tickets
    they may see, since a repo can belong to several projects and a ticket to only one."""
    here = [r for r in f.spec.repos if repos is None or r in repos]

    def ticket(row: dict) -> dict:
        return row if keys is None or row["ticket"] in keys else {**row, "ticket": None}

    queue = _queue(con)
    asked = bool(db.get_control(con, WANTED, ""))
    checks = con.execute(
        "SELECT ticket, repo, finding, op, kind, outcome, main_outcome, verdict, reason, at FROM security_checks"
        f" WHERE repo IN ({_marks(here)}) ORDER BY id DESC LIMIT 200",
        here,
    )
    return {
        "enabled": f.spec.security.enabled,
        "scan_every_h": f.spec.security.scan_every_h,
        "scanning": _running(con, now, here),
        "scan_wanted": asked or any(r in queue for r in here),
        "repos": [source_review.summary(con, r) for r in here],
        "attacks": [ticket(r) for r in attacks(con, here)],
        "source": [
            ticket({k: v for k, v in r.items() if k not in ("fp", "quote", "twins")})
            for r in source_review.findings(con)
            if r["repo"] in here
        ],
        "checks": [dict(r) for r in checks if keys is None or r["ticket"] in keys][:60],
        "scoreboard": scoreboard(f, con, here),
        "coverage": surface.coverage(con, here),
    }


def _marks(items) -> str:
    return ",".join("?" * len(items)) or "NULL"


def _queue(con) -> list[str]:
    return [r for r in db.get_control(con, "security_scan_queue", "").split(",") if r]


def repo_of(con, kind: str, fid: int) -> str | None:
    """The repo a finding is about: `attack` (proven by the red team) or `source`."""
    row = con.execute(
        "SELECT repo FROM source_findings WHERE id = ?"
        if kind == "source"
        else "SELECT c.target AS repo FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        " WHERE f.id = ?",
        (fid,),
    ).fetchone()
    return row["repo"] if row else None


def attacks(con, repos: list[str]) -> list[dict]:
    """What the red team reported. `proven`: the attack worked again when repeated, and not on a build that should be
    safe. Drills are marked: their flaw was planted, and the repo never had it."""
    out = []
    for r in con.execute(
        "SELECT f.*, c.plants, c.target FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        f" WHERE f.status != 'duplicate' AND c.target IN ({_marks(repos)}) ORDER BY f.id DESC LIMIT 100",
        repos,
    ):
        keep = ("id", "title", "severity", "cwe", "impact", "status", "ticket", "found_at", "fixed_at", "campaign")
        ops = json.loads(r["ops_json"]).get("ops", [])
        proven = r["status"] in ("open", "regressed", "fixed")
        about = {"repo": r["target"], "ops": ops, "drill": bool(r["plants"]), "proven": proven}
        out.append({**{k: r[k] for k in keep}, **about})
    return out


HIDE = re.compile(r"(?i)pass(word|wd)?|token|secret|authorization|cookie")


def _masked(v):
    """The accounts in a proof are throwaway ones, but a password or token on screen is a bad habit either way."""
    if isinstance(v, dict):
        return {k: "…" if HIDE.search(k) else _masked(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_masked(x) for x in v]
    if isinstance(v, str) and v[:1] in "{[":
        try:
            return json.dumps(_masked(json.loads(v)), ensure_ascii=False)
        except ValueError:  # cut short when it was recorded, so its keys cannot be told apart
            return re.sub(r'(?i)("[^"]*(?:pass|token|secret)[^"]*"\s*:\s*)"[^"]*"?', r'\1"…"', v)
    return v


def proof(f, con, fid: int, by: str, now: float) -> dict:
    """What was sent and what came back when a flaw was proven, beside the legitimate requests it was compared with.
    A working attack, so it is asked for one finding at a time and each look is recorded."""
    row = con.execute("SELECT id, title, chain_dir, ops_json FROM redteam_findings WHERE id = ?", (fid,)).fetchone()
    if row is None:
        raise KeyError(f"no finding {fid}")
    runs, home = [], f.path(f.spec.paths.runs).resolve()
    folder = Path(row["chain_dir"]).resolve()
    mine = set(json.loads(row["ops_json"]).get("ops", []))
    for file in sorted(folder.glob("proofs-*.json")) if home in folder.parents else []:
        for r in json.loads(file.read_text()):
            op, res = r["proof"]["op"], r["fresh"]
            if op in mine:
                runs.append(
                    {
                        "op": op,
                        "outcome": res["outcome"],
                        "reason": res["reason"],
                        "attack": _masked(res.get("attack", [])),
                        "control": _masked(res.get("control", [])),
                    }
                )
    db.event(con, None, "security_proof_viewed", now, finding=fid, by=by)
    return {"id": fid, "title": row["title"], "runs": runs, "missing": sorted(mine - {r["op"] for r in runs})}


CHAT = "security-chat"


def ask(ctx: HarnessContext, question: str, history: list[dict], repos=None, keys=None) -> dict:
    """Answer a question from what is already known. It reads; a person starts scans, dismisses and files."""
    v = view(ctx.factory, ctx.con, ctx.clock(), repos, keys)
    keep = ("id", "severity", "title", "cwe", "file", "line", "status", "ticket", "repo", "source")
    known = {
        "repos": v["repos"],
        "findings": [{k: r[k] for k in keep} for r in v["source"][:60]],
        "proven_flaws": [r for r in v["attacks"] if not r["drill"]][:30],
        "checks_on_changes": v["checks"][:20],
        "scoreboard": v["scoreboard"],
        "attack_coverage": v["coverage"],
    }
    asked = {"question": question.strip()[:1000], "earlier": history[-6:], "known": known}
    out, usage = run_agent(ctx, ticket=CHAT, role="security-assistant", stage=CHAT, inputs=asked, budgeted=False)
    return {**out.model_dump(), "cost_usd": usage.cost_usd, "scripted": ctx.harness.name == "fake"}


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


TYPES = {
    "CWE-639": "Another person's record",
    "CWE-269": "A role the member should not have",
    "CWE-306": "Reached with no sign-in",
    "CWE-915": "A field the caller must not set",
    "CWE-613": "A session that outlives logout",
    "CWE-942": "Any website is trusted (CORS)",
    "CWE-307": "No limit on sign-in attempts",
    "CWE-79": "Script runs from user text (XSS)",
    "CWE-89": "User input run as SQL (injection)",
    "CWE-22": "A file reached outside its folder",
}


@functools.lru_cache(maxsize=256)
def _plant(text: str) -> tuple[str, str]:
    """(repo, cwe) of a plant file. Keyed by the whole text, so an edited file is simply another entry."""
    about = yaml.safe_load(text)
    return about["repo"], about.get("cwe", "")


def scoreboard(f, con, repos: list[str] | None = None) -> dict:
    """How well the lab itself does. Every rate has the count behind it; no data is None, never 0%."""
    repos = list(f.spec.repos) if repos is None else repos
    marks, types = _marks(repos), {}

    def of(cwe: str) -> dict:
        new = {"drills": 0, "caught": 0, "proven": 0, "fixed": 0, "avg_days_to_fix": None}
        return types.setdefault(cwe or "unclassified", {"name": TYPES.get(cwe, cwe or "Not classified"), **new})

    plants = {}
    for p in sorted((f.root / "security" / "plants").glob("*.yaml")):
        repo, cwe = _plant(p.read_text())
        if repo not in repos:
            continue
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
        row = of(cwe)
        row["drills"] += len(ran)
        row["caught"] += caught
    drills, caught = sum(p["drills"] for p in plants.values()), sum(p["caught"] for p in plants.values())

    sources = {}
    for r in con.execute(
        "SELECT source, sum(status = 'dismissed') AS dismissed, sum(status = 'filed') AS filed, count(*) AS total"
        f" FROM source_findings WHERE status != 'rejected' AND repo IN ({marks}) GROUP BY source ORDER BY source",
        repos,
    ):
        decided = r["dismissed"] + r["filed"]
        sources[r["source"]] = {
            "found": r["total"],
            "decided": decided,
            "false_alarm_rate": round(r["dismissed"] / decided, 3) if decided else None,
        }
    verdicts = {
        r[0]: r[1]
        for r in con.execute(
            f"SELECT verdict, count(*) FROM security_checks WHERE repo IN ({marks}) GROUP BY verdict", repos
        )
    }
    real = (
        " FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        f" WHERE c.plants = '' AND f.status != 'duplicate' AND c.target IN ({marks})"
    )
    fix = con.execute(
        f"SELECT count(*), avg(f.fixed_at - f.found_at){real} AND f.fixed_at IS NOT NULL", repos
    ).fetchone()
    for r in con.execute(
        f"SELECT f.cwe, count(*) AS proven, sum(f.fixed_at IS NOT NULL) AS fixed, avg(f.fixed_at - f.found_at) AS took"
        f"{real} AND f.status IN ('open', 'regressed', 'fixed') GROUP BY f.cwe",
        repos,
    ):
        row = of(r["cwe"])
        row["proven"], row["fixed"] = r["proven"], r["fixed"]
        row["avg_days_to_fix"] = round(r["took"] / 86400, 1) if r["fixed"] else None
    return {
        "plants": plants,
        "types": types,
        "cost": _cost(con, repos, sum(t["proven"] for t in types.values())),
        "drills": drills,
        "detection_rate": round(caught / drills, 3) if drills else None,
        "sources": sources,
        "checks": {v: verdicts.get(v, 0) for v in ("pass", "block", "advice", "infra")},
        "real_flaws_fixed": fix[0],
        "avg_days_to_fix": round(fix[1] / 86400, 1) if fix[0] else None,
    }


def _cost(con, repos: list[str], proven: int) -> dict:
    """Money really spent looking for flaws: the scripted model's prices are pretend, so they do not count."""
    marks = _marks(repos)
    spent = con.execute(
        "SELECT COALESCE(sum(cost_usd), 0) FROM runs r WHERE harness != 'fake' AND ("
        f" EXISTS (SELECT 1 FROM source_scans s WHERE r.ticket = 'scan-' || s.id AND s.repo IN ({marks}))"
        " OR EXISTS (SELECT 1 FROM redteam_campaigns c WHERE (r.ticket = c.id OR r.ticket LIKE c.id || '-%')"
        f" AND c.target IN ({marks})))",
        [*repos, *repos],
    ).fetchone()[0]
    confirmed = con.execute(
        "SELECT count(*) FROM source_findings WHERE source = 'review' AND status IN ('open', 'filed', 'gone')"
        f" AND repo IN ({marks})",
        repos,
    ).fetchone()[0]
    found = proven + confirmed
    return {
        "spent_usd": round(spent, 2),
        "flaws": found,
        "per_flaw_usd": round(spent / found, 2) if found and spent else None,
    }


# ------------------------------------------------------------------------------------------- scans: schedule, request


def _running(con, now: float, repos: list[str] | None = None) -> bool:
    return bool(
        con.execute(
            "SELECT 1 FROM source_scans WHERE status = 'running' AND started_at > ?"
            + (f" AND repo IN ({_marks(repos)})" if repos is not None else ""),
            (now - STUCK_S, *(repos or [])),
        ).fetchone()
    )


def request_scan(con, by: str, repos: set[str] | None = None) -> bool:
    """Ask the runner for a scanners-only scan of every repo, or of `repos`. False when it is already asked for."""
    if repos is not None:
        queue = _queue(con)
        new = sorted(repos - set(queue))
        if not new or db.get_control(con, WANTED, ""):
            return False
        db.set_control(con, "security_scan_queue", ",".join([*queue, *new]))
        db.event(con, None, "security_scan_asked", time.time(), by=by, repos=new)
        return True
    if db.get_control(con, WANTED, ""):
        return False
    db.set_control(con, WANTED, by)
    db.event(con, None, "security_scan_asked", time.time(), by=by, repos="all")
    return True


RISKY = re.compile(
    r"(^|/)(Dockerfile[^/]*|docker-compose[^/]*|pyproject\.toml|uv\.lock|requirements[^/]*\.txt|package(-lock)?\.json"
    r"|yarn\.lock|pnpm-lock\.yaml|go\.(mod|sum)|Cargo\.(toml|lock)|Gemfile(\.lock)?)$|^\.github/workflows/"
)


def after_merge(f, con, ticket: str, repo: str, verify: dict, now: float) -> bool:
    """Queue the scanners for a repo whose merge touched routes, dependencies or the build. No model is called."""
    spec, checks = f.spec.security, verify.get("security_checks") or {}
    routes = checks.get("changed_routes", 0) + checks.get("changed_not_tried", 0)
    if not (spec.enabled and spec.scan_after_risky_merge):
        return False
    if not routes and not any(RISKY.search(n) for n in verify.get("changed_files", [])):
        return False
    queue = _queue(con)
    if repo not in queue:
        db.set_control(con, "security_scan_queue", ",".join([*queue, repo]))
        db.event(con, ticket, "security_scan_queued", now, repo=repo, why="risky merge")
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
    queue = [r for r in _queue(con) if r in f.spec.repos]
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
