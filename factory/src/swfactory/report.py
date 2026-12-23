"""The Lead's report (Markdown + JSON), attached to the PR. The prose (3-line summary, risks) comes from the Lead
agent; every number comes from the run store, so the report can't invent costs or results.
"""

from __future__ import annotations

import json
import sqlite3


def agent_rows(con: sqlite3.Connection, ticket: str) -> list[dict]:
    rows = con.execute(
        "SELECT agent, model, COUNT(*) AS calls, SUM(tokens_in) AS tin, SUM(tokens_out) AS tout,"
        " SUM(tokens_cached) AS tcached, SUM(cost_usd) AS cost, SUM(duration_s) AS secs,"
        " SUM(status = 'ok') AS ok FROM runs WHERE ticket = ? AND agent NOT IN ('scorer', 'improver')"
        " GROUP BY agent, model ORDER BY MIN(id)",
        (ticket,),
    ).fetchall()
    return [
        {
            "agent": r["agent"],
            "model": r["model"],
            "attempts": r["calls"],
            "tokens_in": r["tin"],
            "tokens_out": r["tout"],
            "tokens_cached": r["tcached"],
            "cost_usd": round(r["cost"], 4),
            "seconds": round(r["secs"], 1),
            "outcome": "ok" if r["ok"] == r["calls"] else f"{r['calls'] - r['ok']} invalid output(s)",
        }
        for r in rows
    ]


SEALED_NOT_RUN = {
    "none": "not run: QA wrote none",
    "not-configured": "not run: this repo's profile has no `sealed:` section",
    "unusable": "**not run: their own setup fails on the code before this change, so check the criteria by hand**",
}


def sealed_line(sealed: dict) -> str:
    if sealed.get("status") == "ran":
        ok = sealed["passed"] == sealed["total"]
        return f"{'pass' if ok else 'FAIL'}: {sealed['passed']} of {sealed['total']}"
    return SEALED_NOT_RUN.get(sealed.get("status", ""), f"not run ({sealed.get('status', 'unknown')})")


def security_checks_line(s: dict) -> str:
    """Attacks run on the change: counts only, since a pull request may be public."""
    if s.get("error"):
        return f"not run ({s['error']})"
    alike, new, untried = s.get("similar_routes", 0), s.get("changed_routes", 0), s.get("changed_not_tried", 0)
    pages, pages_untried = s.get("changed_pages", 0), s.get("pages_not_tried", 0)
    known = s["own"] + s["standing"] + alike
    parts = []
    if known:
        known_closed = s.get("known_passed", s["passed"] - s.get("changed_passed", 0) - s.get("pages_passed", 0))
        parts.append(f"{known_closed} of {known} known flaws stay closed")
        if alike:
            parts[0] += f" ({alike} of them tried on similar routes)"
    if new:
        parts.append(f"{s['changed_passed']} of {new} routes this change can reach refuse another person's record")
    if untried:
        parts.append(f"{untried} of its routes have no attack that fits")
    if pages:
        parts.append(f"{s.get('pages_passed', 0)} of {pages} page checks show user text without running it")
    if pages_untried:
        parts.append(f"{pages_untried} page checks did not run")
    if s["advice"]:
        parts.append(f"{s['advice']} still open but not blocking")
    if s["could_not_run"]:
        parts.append(f"{s['could_not_run']} could not run")
    head = "FAIL" if s["blocked_the_change"] else "pass" if known or new or pages else "not checked"
    return f"{head}: " + "; ".join(parts)


def build(
    con: sqlite3.Connection,
    ticket: dict,
    spec: dict,
    plan: dict,
    verify: dict,
    summary: dict,
    pr_draft: bool,
    rework_loops: int,
) -> tuple[str, dict]:
    agents = agent_rows(con, ticket["key"])
    total = round(sum(a["cost_usd"] for a in agents), 4)
    criteria = verify.get("criteria", [])
    data = {
        "ticket": ticket["key"],
        "title": ticket["title"],
        "summary": summary.get("summary", []),
        "risks": summary.get("risks", []),
        "agents": agents,
        "total_cost_usd": total,
        "criteria": criteria,
        "suites": verify.get("suites", []),
        "perf": verify.get("perf"),
        "security": verify.get("security"),
        "sealed": verify.get("sealed"),
        "rework_loops": rework_loops,
        "draft": pr_draft,
        "plan": plan,
    }
    lines = [f"## {ticket['key']}: {ticket['title']}", ""]
    if pr_draft:
        lines += ["> **Draft:** verification still failed after the rework limit. A person needs to take over.", ""]
    lines += [
        *summary.get("summary", []),
        "",
        "### Acceptance criteria",
        "",
        "| # | Criterion | Result | Evidence |",
        "|---|---|---|---|",
    ]
    for c in criteria:
        crit = spec.get("criteria", [])[c["index"] - 1] if c["index"] - 1 < len(spec.get("criteria", [])) else {}
        text = f"Given {crit.get('given', '')}, when {crit.get('when', '')}, then {crit.get('then', '')}"
        lines.append(f"| {c['index']} | {text} | {c['status']} | {c.get('evidence', '').replace('|', '/')} |")
    lines += ["", "### Checks", "", "| Check | Result | Time |", "|---|---|---|"]
    for s in verify.get("suites", []):
        lines.append(f"| {s['name']} | {'pass' if s['ok'] else 'FAIL'} | {s['seconds']:g}s |")
    perf = verify.get("perf")
    if perf:
        lines.append(f"| perf (p95 vs main) | {'pass' if perf['ok'] else 'FAIL'}: {perf['note']} | |")
    if verify.get("sealed"):
        lines.append(f"| hidden acceptance tests | {sealed_line(verify['sealed'])} | |")
    if verify.get("security_checks"):
        lines.append(f"| security attacks on this change | {security_checks_line(verify['security_checks'])} | |")
    for c in verify.get("extra_checks", []):
        lines.append(f"| {c['name']} | {'FAIL' if c['status'] == 'fail' else c['status']}: {c['line']} | |")
    sec = verify.get("security") or {}
    if sec:
        lines.append(f"| security review | {sec.get('verdict', '?')} ({len(sec.get('findings', []))} findings) | |")
        if sec.get("unreviewed_chars"):
            lines.append(
                f"| **not covered by the security review** | the last {sec['unreviewed_chars']:,} characters of a very "
                "long diff | |"
            )
    lines += [
        "",
        f"Rework loops: {rework_loops}",
        "",
        "### Agents",
        "",
        "| Agent | Model | Attempts | Tokens in | Out | Cached | Cost | Time | Outcome |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for a in agents:
        lines.append(
            f"| {a['agent']} | {a['model']} | {a['attempts']} | {a['tokens_in']} | {a['tokens_out']} | "
            f"{a['tokens_cached']} | ${a['cost_usd']:.4f} | {a['seconds']:g}s | {a['outcome']} |"
        )
    lines.append(f"| **total** | | | | | | **${total:.4f}** | | |")
    if summary.get("risks"):
        lines += ["", "### Risks", "", *[f"- {r}" for r in summary["risks"]]]
    lines += ["", "_Written by the Software Factory Lead. Numbers come from the run store._"]
    return "\n".join(lines), json.loads(json.dumps(data, default=str))
