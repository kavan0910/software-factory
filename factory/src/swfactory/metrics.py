"""Factory-wide metrics (layer 04), computed from the run store; nothing here is entered by hand.

Delivery: cost per merged PR, revert rate (14 days), human touches per PR, cycle time per stage
(ticket -> approved -> PR -> first review -> merge), clarification rounds and rework loops per ticket.
Clarification (R5): questions per ticket, time to spec, the rate assumptions are corrected at /approve, and the
trend per creator. Evals: pass rate, mean score and cost per scorer. Learning: lessons by status, improver PRs.
"""

from __future__ import annotations

import json
import sqlite3
from statistics import median


def _first(trans: list[sqlite3.Row], state: str) -> float | None:
    return next((r["at"] for r in trans if r["to_state"] == state), None)


def _hours(a: float | None, b: float | None) -> float | None:
    return round((b - a) / 3600, 2) if a is not None and b is not None and b >= a else None


def _med(xs: list[float | None]) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(median(xs), 2) if xs else None


def _mean(xs: list[float]) -> float | None:
    return round(sum(xs) / len(xs), 3) if xs else None


def compute(con: sqlite3.Connection, since: float | None = None) -> dict:
    q = "SELECT * FROM tickets" + (" WHERE created_at >= ?" if since else "") + " ORDER BY created_at"
    tickets = con.execute(q, (since,) if since else ()).fetchall()
    per = []
    for t in tickets:
        trans = con.execute("SELECT * FROM transitions WHERE ticket = ? ORDER BY id", (t["key"],)).fetchall()
        flags = json.loads(t["flags_json"] or "{}")
        cost = con.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE ticket = ? AND agent NOT IN ('scorer', 'improver')",
            (t["key"],),
        ).fetchone()[0]
        human = sum(
            json.loads(r["detail"]).get("n", 1)
            for r in con.execute("SELECT detail FROM events WHERE ticket = ? AND kind = 'human_comment'", (t["key"],))
        )
        preds = con.execute("SELECT COUNT(*) FROM predictions WHERE ticket = ?", (t["key"],)).fetchone()[0]
        approved = next(
            (r["at"] for r in trans if r["to_state"] == "plan" and r["from_state"] == "awaiting-approval"), None
        )
        merged = _first(trans, "merged")
        per.append(
            {
                "key": t["key"],
                "creator": t["creator"],
                "state": t["state"],
                "cost": cost,
                "merged": merged is not None,
                "reverted": bool(flags.get("reverted")),
                "human_touches": human + flags.get("review_rounds", 0),
                "rounds": t["round"],
                "rework": flags.get("rework", 0),
                "questions": preds,
                "clarify_level": flags.get("clarify_level"),
                "assumptions": len(flags.get("assumptions_posted", [])),
                "assumptions_corrected": len(flags.get("assumptions_corrected", [])),
                "ticket_to_approved_h": _hours(t["created_at"], approved),
                "approved_to_pr_h": _hours(approved, _first(trans, "awaiting-review")),
                "pr_to_first_review_h": _hours(_first(trans, "awaiting-review"), flags.get("first_review_at")),
                "first_review_to_merge_h": _hours(flags.get("first_review_at"), merged),
                "time_to_spec_h": _hours(t["created_at"], _first(trans, "awaiting-approval")),
            }
        )
    merged = [p for p in per if p["merged"]]
    assumed = sum(p["assumptions"] for p in per)
    out = {
        "tickets": len(per),
        "merged": len(merged),
        "cost_per_merged_pr_usd": round(sum(p["cost"] for p in per) / len(merged), 4) if merged else None,
        "revert_rate": round(sum(p["reverted"] for p in merged) / len(merged), 3) if merged else None,
        "human_touches_per_pr": _mean([p["human_touches"] for p in merged]),
        "cycle_time_h": {
            k: _med([p[k] for p in per])
            for k in ("ticket_to_approved_h", "approved_to_pr_h", "pr_to_first_review_h", "first_review_to_merge_h")
        },
        "clarification_rounds_per_ticket": _mean([p["rounds"] for p in per]),
        "rework_loops_per_ticket": _mean([p["rework"] for p in per]),
        "questions_per_ticket": _mean([p["questions"] for p in per]),
        "time_to_spec_h": _med([p["time_to_spec_h"] for p in per]),
        "assumption_correction_rate": round(sum(p["assumptions_corrected"] for p in per) / assumed, 3)
        if assumed
        else None,
        "by_creator": {},
        "scorers": {},
        "lessons": {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM lessons GROUP BY status")},
        "improver_prs": [dict(r) for r in con.execute("SELECT scorer, title, status, pr_url FROM improvements")],
    }
    for p in per:
        c = out["by_creator"].setdefault(p["creator"], {"tickets": 0, "questions": [], "levels": []})
        c["tickets"] += 1
        c["questions"].append(p["questions"])
        c["levels"].append(p["clarify_level"])
    for r in con.execute(
        "SELECT scorer, COUNT(*) AS n, AVG(passed) AS pass_rate, AVG(score) AS mean, SUM(cost_usd) AS cost"
        " FROM scores GROUP BY scorer ORDER BY scorer"
    ):
        out["scorers"][r["scorer"]] = {
            "runs": r["n"],
            "pass_rate": round(r["pass_rate"], 3),
            "mean_score": round(r["mean"], 3),
            "cost_usd": round(r["cost"], 4),
        }
    # Sealed scenarios (R6.4): a first verify that passes every sealed scenario is the strongest trust evidence.
    firsts, caught = {}, set()
    for r in con.execute("SELECT ticket, detail FROM events WHERE kind = 'sealed_run' ORDER BY id"):
        d = json.loads(r["detail"])
        firsts.setdefault(r["ticket"], d["passed"] == d["total"])
        if d["passed"] < d["total"]:
            caught.add(r["ticket"])
    out["sealed"] = {
        "tickets": len(firsts),
        "first_try_pass_rate": round(sum(firsts.values()) / len(firsts), 3) if firsts else None,
        "tickets_caught": len(caught),  # a sealed scenario failed at least once (the change was sent back)
    }
    hooks = con.execute(
        "SELECT hook, COUNT(*) AS n, SUM(ok = 0 AND blocking = 1) AS blocked FROM hook_runs GROUP BY hook ORDER BY hook"
    ).fetchall()
    out["hooks"] = {h["hook"]: {"runs": h["n"], "blocked": h["blocked"] or 0} for h in hooks}
    out["charters"] = {
        r["name"]: {
            "status": r["status"],
            "beats": r["beats"],
            "objectives_met": sum(1 for o in json.loads(r["objectives_json"]) if o.get("met")),
            "objectives": len(json.loads(r["objectives_json"])),
        }
        for r in con.execute("SELECT * FROM charters ORDER BY name")
    }
    out["missions"] = {
        r["parent"]: {"milestones": r["n"], "closed": r["closed"]}
        for r in con.execute(
            "SELECT parent, COUNT(*) AS n, SUM(status = 'closed') AS closed FROM mission_milestones GROUP BY parent"
        )
    }
    out["scorer_cost_usd"] = round(sum(s["cost_usd"] for s in out["scorers"].values()), 4)
    out["per_ticket"] = per
    return out
