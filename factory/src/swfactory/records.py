"""What the factory knows, as the six records its parts exchange (packages/records). Read-only: the database stays the
line's own memory, and this is how anything else sees it.

A ticket's plan, change and release are also written to runs/<ticket>/records/ when they come about, so a tool that
follows the line needs nothing but the files. Findings are never written there: they are private, and only
`factory records finding` gives them, to whoever runs the factory.
"""

from __future__ import annotations

import json
import sqlite3

from swf_records import Change, Check, Component, Decision, Finding, Health, Plan, Proof, Record, Release, read, write

from . import db

APPROVED = "plan approved by "
STATUS = {"advice": "warn", "not checked": "unavailable"}  # extras.Check -> a record's check
# How the two finding tables name what the record calls by one name.
FINDING_STATUS = {"unverified": "unsure", "gone": "fixed", "rejected": "dismissed"}


def _ticket(con: sqlite3.Connection, key: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise ValueError(f"no ticket {key}")
    return row


def plan(con: sqlite3.Connection, key: str) -> Plan | None:
    """The spec and the plan together: what was asked for, and how. None while there is no plan."""
    t = _ticket(con, key)
    if not t["plan_json"]:
        return None
    spec, p, flags = json.loads(t["spec_json"] or "{}"), json.loads(t["plan_json"]), json.loads(t["flags_json"] or "{}")
    # Approved is what the last move out of the plan's gate says; a plan sent back for changes is a draft again.
    last = con.execute(
        "SELECT to_state, why, at FROM transitions WHERE ticket = ? AND from_state = 'awaiting-plan-approval'"
        " AND to_state IN ('implement', 'plan') ORDER BY id DESC LIMIT 1",
        (key,),
    ).fetchone()
    ok = last is not None and last["to_state"] == "implement" and t["state"] not in ("plan", "awaiting-plan-approval")
    return Plan(
        ticket=key,
        repo=t["repo"],
        title=t["title"],
        **{k: spec[k] for k in ("summary", "criteria", "assumptions", "out_of_scope", "abuse_cases") if k in spec},
        subtasks=p["subtasks"],
        size=p["size"],
        **{k: p[k] for k in ("touches_sensitive", "touches_schema", "flag", "risks", "breaks") if k in p},
        decisions=[{**d, "decision": str(d["decision"])} for d in p.get("decisions", [])],
        revision=max(1, flags.get("plan_version", 1)),
        status="approved" if ok else "draft",
        approved_by=last["why"].removeprefix(APPROVED) if ok else "",
        approved_at=last["at"] if ok else None,
    )


def _checks(v: dict) -> list[Check]:
    """The evidence of the last verify. A pull request shows it, so a security check says pass or fail and no more."""
    out = [Check(name=s["name"], status="pass" if s["ok"] else "fail") for s in v.get("suites", [])]
    for c in v.get("criteria", []):
        out.append(Check(name=f"criterion {c['index']}", status="pass" if c["status"] == "pass" else "fail"))
    if perf := v.get("perf"):
        status = "unavailable" if perf.get("infra") else "pass" if perf.get("ok") else "fail"
        out.append(Check(name="performance", status=status, detail=perf.get("note", "")))
    if sec := v.get("security"):
        passed = "warn" if sec.get("unreviewed_chars") else "pass"
        out.append(Check(name="security review", status=passed if sec.get("verdict") == "pass" else "fail"))
    if sealed := v.get("sealed"):
        ran = sealed.get("status") == "ran"
        good = ran and sealed.get("passed") == sealed.get("total")
        status = "pass" if good else "fail" if ran else "unavailable"
        out.append(Check(name="sealed scenarios", status=status))
    for c in v.get("extra_checks", []):
        out.append(Check(name=c["name"], status=STATUS.get(c["status"], c["status"]), detail=c["line"]))
    return out


def change(con: sqlite3.Connection, key: str, base: str = "main") -> Change | None:
    """The ticket's branch and its evidence. None before there is a pull request."""
    t = _ticket(con, key)
    flags = json.loads(t["flags_json"] or "{}")
    pr = flags.get("pr")
    if not pr:
        return None
    verify = flags.get("verify") or {}
    checks = _checks(verify)
    return Change(
        ticket=key,
        repo=t["repo"],
        branch=pr.get("branch", ""),
        base=base,
        base_commit=pr.get("base_sha", ""),
        commit=pr.get("head_sha", ""),
        summary=flags.get("change_summary", ""),
        files=verify.get("changed_files", []),
        checks=checks,
        ready=bool(checks) and not flags.get("draft") and all(c.status != "fail" for c in checks),
        url=pr.get("url", ""),
    )


def releases(con: sqlite3.Connection, *, ticket: str | None = None, repos: list[str] | None = None) -> list[Release]:
    rows = con.execute("SELECT * FROM releases WHERE (? IS NULL OR ticket = ?) ORDER BY id", (ticket, ticket))
    return [
        Release(
            id=str(r["id"]),
            ticket=r["ticket"],
            repo=r["repo"],
            commit=r["sha"],
            status=r["status"],
            where=r["staging"],
            health=Health(**{k: r[k] for k in ("requests", "errors", "error_rate", "p95_ms")}),
            started_at=r["started_at"],
            decided_at=r["decided_at"],
        )
        for r in rows
        if repos is None or r["repo"] in repos
    ]


def findings(con: sqlite3.Connection, repos: list[str]) -> list[Finding]:
    """Private. Flaws shown by an attack, then the ones read in the code. A drill's planted flaws are not findings."""
    marks = ",".join("?" * len(repos))
    out = []
    for r in con.execute(
        "SELECT f.*, c.target FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        f" WHERE f.status != 'duplicate' AND c.plants = '' AND c.target IN ({marks}) ORDER BY f.id",
        repos,
    ):
        again = con.execute(
            "SELECT json_extract(detail, '$.outcome') AS outcome, at FROM events WHERE kind = 'redteam_verified'"
            " AND json_extract(detail, '$.finding') = ? ORDER BY id DESC LIMIT 1",
            (r["id"],),
        ).fetchone()
        works = {"reproduced": True, "blocked": False}.get(again["outcome"]) if again else None
        out.append(
            Finding(
                id=f"attack-{r['id']}",
                repo=r["target"],
                source="attack",
                severity=r["severity"],
                cwe=r["cwe"],
                title=r["title"],
                why=r["impact"],
                operations=json.loads(r["ops_json"]).get("ops", []),
                proven=bool(r["verified"]),
                proof=Proof(
                    kind="replay",
                    where=r["chain_dir"],
                    still_works=works,
                    checked_at=again["at"] if again else None,
                ),
                status=FINDING_STATUS.get(r["status"], r["status"]),
                ticket=r["ticket"] or "",
                found_at=r["found_at"],
                fixed_at=r["fixed_at"],
            )
        )
    for r in con.execute(f"SELECT * FROM source_findings WHERE repo IN ({marks}) ORDER BY id", repos):
        out.append(
            Finding(
                id=f"source-{r['id']}",
                **{k: r[k] for k in ("repo", "source", "severity", "cwe", "title", "why", "fix", "file", "line")},
                status=FINDING_STATUS.get(r["status"], r["status"]),
                ticket=r["ticket"] or "",
                found_at=r["found_at"],
            )
        )
    return out


def components(con: sqlite3.Connection, project: str) -> list[Component]:
    """The project's repos as the system map last read them, as that project may see them."""
    from .knowledge.system_map import Scope

    scope = Scope(con, project)
    return [
        Component(
            name=r.name,
            repo=r.name,
            **{k: r.about.get(k) or "" for k in ("kind", "owner", "purpose")},
            depends_on=[d["name"] for d in scope.depends_on(r)],
            provides=r.about.get("provides", []),
            hosts=r.about.get("hosts", []),
            serves=[x.op for x in r.routes.values()],
            calls=list(dict.fromkeys(c.op for c in r.calls)),
            commit=r.sha or "",
        )
        for r in scope.repos
    ]


def decisions(con: sqlite3.Connection, project: str, now: float) -> list[Decision]:
    from .knowledge.decisions import listed

    same = ("title", "context", "status", "temporary", "target", "review_when", "paths", "proposed_by", "proposed_at")
    return [
        Decision(
            id=str(d["id"]),
            **{k: d[k] for k in same},
            repo=d["repo"] or "",
            review_by=d["review_by"] or "",
            supersedes=str(d["supersedes"] or ""),
            decided_by=d["decided_by"] or "",
            decided_at=d["decided_at"],
        )
        for d in listed(con, project, now)
    ]


def keep(line, key: str) -> None:
    """Write the ticket's records beside its runs, as they are now. The line calls it after each move that settles one.
    A copy for other tools: a disk that is full is an event, never a reason to stop a ticket."""
    try:
        row = _ticket(line.con, key)
        spec = line.f.spec.repos.get(row["repo"])
        folder = line.f.path(line.f.spec.paths.runs) / key / "records"
        made: list[tuple[str, Record | None]] = [
            ("plan", plan(line.con, key)),
            ("change", change(line.con, key, spec.default_branch if spec else "main")),
            *[(f"release-{r.id}", r) for r in releases(line.con, ticket=key)],
        ]
        for name, record in made:
            if record is not None:
                write(folder / f"{name}.json", record)
        # A release that goes live takes the place of another ticket's, whose record would go on saying "released".
        for r in releases(line.con, repos=[row["repo"]]):
            old = folder.parents[1] / r.ticket / "records" / f"release-{r.id}.json"
            if r.ticket != key and r.status == "superseded" and old.exists() and read(old).status != r.status:
                write(old, r)
    except Exception as e:  # noqa: BLE001 - see above
        db.event(line.con, key, "records_error", line.clock(), error=f"{type(e).__name__}: {e}"[:500])
