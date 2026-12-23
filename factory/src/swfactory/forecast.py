"""What a plan is likely to cost, shown to the person who approves it.

Only counted facts: what finished tickets like this one cost, how long they took from approval to a pull request, and
how many went back to the Dev. "Like this one" is the narrowest group with enough tickets in it: same size and type of
work, then same size, then any, always in the same project and repo. Under MIN_TICKETS there is no number, only the
reason. Tickets built by the scripted model never mix with real ones: their cost is made up.
"""

from __future__ import annotations

import json
import sqlite3
from statistics import median

MIN_TICKETS = 3
OFF_THE_LINE = ("scorer", "improver")  # not charged to a ticket, as in the report


def _finished(con: sqlite3.Connection, t) -> list[dict]:
    rows = con.execute(
        "SELECT key, work_type, size, flags_json FROM tickets WHERE repo = ? AND project IS ? AND key != ?",
        (t.repo, t.project, t.key),
    ).fetchall()
    out = []
    for r in rows:
        fl = json.loads(r["flags_json"] or "{}")
        if not fl.get("merged_at"):
            continue
        runs = con.execute(
            f"SELECT SUM(cost_usd) AS cost, SUM(harness = 'fake') AS scripted, COUNT(*) AS n FROM runs WHERE ticket = ?"
            f" AND agent NOT IN ({','.join('?' * len(OFF_THE_LINE))})",
            (r["key"], *OFF_THE_LINE),
        ).fetchone()
        if not runs["n"]:
            continue
        at = {
            x["to_state"]: x["at"]
            for x in con.execute(
                "SELECT to_state, MIN(at) AS at FROM transitions WHERE ticket = ? AND to_state IN"
                " ('implement', 'awaiting-review') GROUP BY to_state",
                (r["key"],),
            )
        }
        hours = (at["awaiting-review"] - at["implement"]) / 3600 if len(at) == 2 else None
        out.append(
            {
                "key": r["key"],
                "work_type": r["work_type"],
                "size": r["size"],
                "cost": runs["cost"] or 0.0,
                "scripted": bool(runs["scripted"]),
                "hours": hours,
                "rework": bool(fl.get("failed_checks") or fl.get("review_rounds")),
                "reverted": bool(fl.get("reverted") or fl.get("rolled_back")),
                "files": set(fl.get("changed") or []),
            }
        )
    return out


def _risks(plan, past: list[dict]) -> list[str]:
    out = []
    if plan.touches_schema:
        out.append("changes the database schema")
    if plan.touches_sensitive:
        out.append("touches files the repo marks sensitive")
    if plan.pattern_breaks:
        out.append(f"departs from {len(plan.pattern_breaks)} of the repo's own patterns")
    files = {f for s in plan.subtasks for f in s.files}
    near = [p for p in past if p["files"] & files]
    bad = [p for p in near if p["rework"] or p["reverted"]]
    if len(near) >= MIN_TICKETS and bad:
        out.append(f"{len(bad)} of {len(near)} earlier tickets on these files needed rework or were reverted")
    return out


def forecast(con: sqlite3.Connection, t, plan, scripted: bool) -> dict:
    past = [p for p in _finished(con, t) if p["scripted"] == scripted]
    same_size = [p for p in past if p["size"] == plan.size]
    groups = [
        (f"{plan.size} tickets of this type", [p for p in same_size if p["work_type"] == t.work_type]),
        (f"{plan.size} tickets", same_size),
        ("tickets of any size", past),
    ]
    out = {"scripted": scripted, "risks": _risks(plan, past)}
    like, group = next(((name, g) for name, g in groups if len(g) >= MIN_TICKETS), ("", []))
    if not group:
        return {**out, "based_on": len(past), "enough": False}
    costs = sorted(p["cost"] for p in group)
    hours = [p["hours"] for p in group if p["hours"] is not None]
    return {
        **out,
        "enough": True,
        "based_on": len(group),
        "like": like,
        "cost_low": round(costs[0], 2),
        "cost_typical": round(median(costs), 2),
        "cost_high": round(costs[-1], 2),
        "hours_typical": round(median(hours), 1) if hours else None,
        "rework": sum(p["rework"] for p in group),
    }


def lines(f: dict | None) -> list[str]:
    """The forecast in plain words, for the plan comment and the plan's page. Empty when there is nothing to say."""
    if not f:
        return []
    out = []
    if f["enough"]:
        when = f", about {f['hours_typical']:g}h to a pull request" if f["hours_typical"] is not None else ""
        out.append(
            f"Forecast: ${f['cost_low']:.2f} to ${f['cost_high']:.2f}, typically ${f['cost_typical']:.2f}{when}. "
            f"{f['rework']} of {f['based_on']} needed rework. Based on {f['based_on']} finished {f['like']} here"
            + (", built by the scripted model, so the cost is not real." if f["scripted"] else ".")
        )
    elif f["based_on"]:
        out.append(f"Forecast: not enough history ({f['based_on']} finished here, {MIN_TICKETS} needed).")
    if f["risks"]:
        out.append("Worth a look: " + "; ".join(f["risks"]) + ".")
    return out


def accuracy(con: sqlite3.Connection, keys: set[str] | None = None) -> dict:
    """How often a merged ticket's cost landed inside the range its approver was shown."""
    inside = total = 0
    for r in con.execute("SELECT key, flags_json FROM tickets"):
        fl = json.loads(r["flags_json"] or "{}")
        f = fl.get("forecast") or {}
        if not fl.get("merged_at") or not f.get("enough") or (keys is not None and r["key"] not in keys):
            continue
        cost = con.execute(
            f"SELECT SUM(cost_usd) FROM runs WHERE ticket = ? AND agent NOT IN ({','.join('?' * len(OFF_THE_LINE))})",
            (r["key"], *OFF_THE_LINE),
        ).fetchone()[0]
        total += 1
        inside += f["cost_low"] <= round(cost or 0, 2) <= f["cost_high"]
    return {"forecasts": total, "inside_range": inside}
