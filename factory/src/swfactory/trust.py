"""Trust-gated plan approval (R4.1), per user × repo.

L0 Supervised (default): every plan waits for /approve-plan.
L1 Spot-check: small and medium plans auto-approve after a veto window; large plans, schema or auth/sensitive
   changes and pattern breaks still wait. Reached after N consecutive plans approved with no edits AND a Pattern
   Conformance pass rate >= threshold (scored from Phase 3; until then only an explicit opt-in reaches L1).
L2 Autonomous: the plan is informational; the PR stays the human gate. Opt-in only, after L1 held for 10 tickets.
A pattern break always forces the gate, at any level. Demotion: one level down on a revert within 14 days, a major
rework request, or a plan that touches a sensitive path.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from .config import TrustSpec
from .schemas import Plan

LEVELS = ["L0", "L1", "L2"]
Gate = tuple[Literal["wait", "veto", "info"], float | None]


def get(con: sqlite3.Connection, user: str, repo: str, spec: TrustSpec, now: float) -> sqlite3.Row:
    row = con.execute("SELECT * FROM trust WHERE user = ? AND repo = ?", (user, repo)).fetchone()
    if row is None:
        con.execute(
            "INSERT INTO trust (user, repo, level, last_change) VALUES (?, ?, ?, ?)",
            (user, repo, spec.default_level, now),
        )
        row = con.execute("SELECT * FROM trust WHERE user = ? AND repo = ?", (user, repo)).fetchone()
    return row


def set_level(con: sqlite3.Connection, user: str, repo: str, level: str, why: str, now: float, spec: TrustSpec) -> None:
    if level not in LEVELS:
        raise ValueError(f"unknown trust level {level!r}")
    cur = get(con, user, repo, spec, now)["level"]
    if cur == level:
        return
    con.execute(
        "UPDATE trust SET level = ?, streak = 0, last_change = ? WHERE user = ? AND repo = ?", (level, now, user, repo)
    )
    con.execute(
        "INSERT INTO trust_log (user, repo, from_level, to_level, why, at) VALUES (?, ?, ?, ?, ?, ?)",
        (user, repo, cur, level, why, now),
    )


def demote(con: sqlite3.Connection, user: str, repo: str, why: str, now: float, spec: TrustSpec) -> None:
    cur = get(con, user, repo, spec, now)["level"]
    if cur != "L0":
        set_level(con, user, repo, LEVELS[LEVELS.index(cur) - 1], f"demoted: {why}", now, spec)


def gate(level: str, plan: Plan, spec: TrustSpec) -> Gate:
    forced = plan.pattern_breaks or plan.size in ("L", "XL") or plan.touches_schema or plan.touches_sensitive
    if level == "L0" or forced:
        return ("wait", None)
    if level == "L1":
        return ("veto", spec.veto_window_h)
    return ("info", None)


def record_plan_outcome(
    con: sqlite3.Connection,
    user: str,
    repo: str,
    *,
    approved_without_edits: bool,
    pattern_pass_rate: float | None,
    now: float,
    spec: TrustSpec,
    review_pass_rate: float | None = None,
) -> None:
    """Called when a plan is approved. Grows or resets the streak and graduates L0 → L1 when earned."""
    row = get(con, user, repo, spec, now)
    streak = row["streak"] + 1 if approved_without_edits else 0
    l1_tickets = row["l1_tickets"] + (1 if row["level"] == "L1" else 0)
    con.execute(
        "UPDATE trust SET streak = ?, l1_tickets = ? WHERE user = ? AND repo = ?", (streak, l1_tickets, user, repo)
    )
    earned = (
        row["level"] == "L0"
        and streak >= spec.l1_streak
        and pattern_pass_rate is not None
        and pattern_pass_rate >= spec.l1_pattern_pass_rate
        and review_pass_rate is not None
        and review_pass_rate >= spec.l1_review_pass_rate
    )
    if earned:
        set_level(
            con,
            user,
            repo,
            "L1",
            f"{streak} plans approved with no edits, pattern pass rate {pattern_pass_rate:.0%},"
            f" review pass rate {review_pass_rate:.0%}",
            now,
            spec,
        )


def override(
    con: sqlite3.Connection, user: str, repo: str, level: str, now: float, spec: TrustSpec, by: str
) -> str | None:
    """/trust L0|L1|L2. L2 requires L1 to have held for spec.l2_after_l1_tickets tickets. Returns a refusal or None."""
    row = get(con, user, repo, spec, now)
    if level == "L2" and not (row["level"] == "L1" and row["l1_tickets"] >= spec.l2_after_l1_tickets):
        return (
            f"L2 needs L1 to hold for {spec.l2_after_l1_tickets} tickets first (now {row['level']}, "
            f"{row['l1_tickets']} at L1)."
        )
    set_level(con, user, repo, level, f"override by {by}", now, spec)
    return None
