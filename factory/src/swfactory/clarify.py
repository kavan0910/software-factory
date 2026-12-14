"""Learned clarification (R5.2, R5.3): how many questions a ticket gets, per creator × repo × work type.

C0 Ask (default): up to 5 numbered questions, then the spec.
C1 Ask only blockers: at most 2 questions (low-confidence, design-changing); the rest become spec assumptions.
   Reached at a hit rate >= 80% over the last 8 tickets with assumptions corrected less than 1 time in 5.
C2 State assumptions: no question round; the declared clarify -> spec skip with an Assumptions block, each line
   citing the lesson or past ticket it came from. Reached at >= 90%, after 3 clean tickets at C1.

Hard triggers always bring questions back for one ticket: a sensitive path, a work type or module never done
before, or (at C2) a low-confidence design-changing prediction. Step-downs: an assumption corrected at /approve,
review rework traced to an assumption, a revert within 14 days, the hit rate falling below the level, or a 60-day
gap. Overrides: /ask-me, /no-questions, and `factory clarify-level` (pins a level). Every change is logged.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

from .brevity import _words
from .config import ClarificationSpec

LEVELS = ["C0", "C1", "C2"]
DAY = 86400.0


@dataclass
class Decision:
    level: str  # the level applied to this ticket
    profile_level: str  # the stored level for the combination
    reason: str
    triggers: list[str] = field(default_factory=list)


def get(con: sqlite3.Connection, creator: str, repo: str, work_type: str, spec: ClarificationSpec, now: float):
    row = con.execute(
        "SELECT * FROM clarify_profile WHERE creator = ? AND repo = ? AND work_type = ?", (creator, repo, work_type)
    ).fetchone()
    if row is None:
        con.execute(
            "INSERT INTO clarify_profile (creator, repo, work_type, level, last_change) VALUES (?, ?, ?, ?, ?)",
            (creator, repo, work_type, spec.default_level, now),
        )
        row = con.execute(
            "SELECT * FROM clarify_profile WHERE creator = ? AND repo = ? AND work_type = ?",
            (creator, repo, work_type),
        ).fetchone()
    return row


def set_level(con, creator, repo, work_type, level, why, now, spec, *, pin: bool | None = None) -> None:
    if level not in LEVELS:
        raise ValueError(f"unknown clarification level {level!r}")
    cur = get(con, creator, repo, work_type, spec, now)
    if pin is not None:
        con.execute(
            "UPDATE clarify_profile SET pinned = ? WHERE creator = ? AND repo = ? AND work_type = ?",
            (int(pin), creator, repo, work_type),
        )
    if cur["level"] == level:
        return
    con.execute(
        "UPDATE clarify_profile SET level = ?, last_change = ?, c1_clean = CASE WHEN ? = 'C1' THEN c1_clean ELSE 0 END"
        " WHERE creator = ? AND repo = ? AND work_type = ?",
        (level, now, level, creator, repo, work_type),
    )
    con.execute(
        "INSERT INTO clarify_log (creator, repo, work_type, from_level, to_level, why, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (creator, repo, work_type, cur["level"], level, why, now),
    )


def step_down(con, creator, repo, work_type, why, now, spec) -> str | None:
    """One level down (unless pinned). Returns the new level when it changed."""
    row = get(con, creator, repo, work_type, spec, now)
    if row["pinned"] or row["level"] == "C0":
        return None
    new = LEVELS[LEVELS.index(row["level"]) - 1]
    set_level(con, creator, repo, work_type, new, f"step down: {why}", now, spec)
    return new


def familiar_modules(con: sqlite3.Connection, repo: str, modules: list[str]) -> tuple[bool, list[str]]:
    """Whether merged tickets in this repo have touched every module the TPM expects this ticket to touch."""
    touched: set[str] = set()
    for r in con.execute(
        "SELECT t.plan_json, t.flags_json FROM tickets t WHERE t.repo = ? AND t.state IN ('merged', 'monitor', 'done')"
        " AND t.plan_json IS NOT NULL",
        (repo,),
    ):
        plan = json.loads(r["plan_json"])
        touched |= {f for s in plan.get("subtasks", []) for f in s.get("files", [])}
        touched |= set(json.loads(r["flags_json"] or "{}").get("changed", []))
    unknown = [m for m in modules if not any(f == m or f.startswith(m.rstrip("/") + "/") for f in touched)]
    return (bool(modules) and not unknown), unknown


def decide(
    con: sqlite3.Connection,
    *,
    creator: str,
    repo: str,
    work_type: str,
    sensitive: bool,
    modules: list[str],
    questions: list,
    override: str | None,
    spec: ClarificationSpec,
    now: float,
) -> Decision:
    row = get(con, creator, repo, work_type, spec, now)
    level = row["level"]
    # A long gap in this combination: drop one level until the factory re-confirms (R5.3).
    if row["last_ticket_at"] and now - row["last_ticket_at"] >= spec.gap_days * DAY and not row["pinned"]:
        level = step_down(con, creator, repo, work_type, f"{spec.gap_days:g} days without a ticket", now, spec) or level
    if override == "ask-me":
        return Decision("C0", level, "asks everything: the creator wrote /ask-me", ["/ask-me"])
    history = con.execute(
        "SELECT COUNT(*) FROM clarify_history WHERE creator = ? AND repo = ? AND work_type = ?",
        (creator, repo, work_type),
    ).fetchone()[0]
    hard: list[str] = []
    if history == 0:
        hard.append(f"first {work_type} ticket from {creator} in {repo}")
    if sensitive:
        hard.append("touches a sensitive path")
    familiar, unknown = familiar_modules(con, repo, modules)
    if modules and unknown and history:
        hard.append("new module(s): " + ", ".join(unknown[:3]))
    if hard:
        return Decision("C0", level, "asks everything: new to this creator, repo or work type, or a hard trigger", hard)
    if level == "C2":
        low = [q for q in questions if q.design_changing and q.confidence < spec.low_confidence]
        if low:
            return Decision(
                "C1", level, "asks only blockers: one prediction that changes the design is unsure", ["low confidence"]
            )
        if not familiar:
            return Decision(
                "C1", level, "asks only blockers: the touched modules are new to the factory", ["modules unknown"]
            )
        return Decision("C2", level, "states assumptions: its predictions for this creator have proved right")
    return Decision(
        level,
        level,
        {"C0": "asks everything", "C1": "asks only blockers"}.get(level, "states assumptions") + " (profile level)",
    )


_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "be",
        "by",
        "do",
        "does",
        "for",
        "from",
        "how",
        "in",
        "include",
        "included",
        "is",
        "it",
        "of",
        "on",
        "or",
        "should",
        "the",
        "their",
        "this",
        "to",
        "what",
        "when",
        "which",
        "who",
        "will",
        "with",
    ]
)


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 2}


def new_questions(asked: list, extra: list, overlap: float = 0.5) -> list:
    """`extra` minus any question that mostly repeats one already asked (shared content words / the smaller set)."""
    kept, seen = [], [_content_words(q.text) for q in asked]
    for q in extra:
        w = _content_words(q.text)
        if w and any(s and len(w & s) / min(len(w), len(s)) >= overlap for s in seen):
            continue
        kept.append(q)
        seen.append(w)
    return kept


def split_for_level(decision: Decision, questions: list, spec: ClarificationSpec) -> tuple[list, list]:
    """(questions to ask, questions to turn into assumptions) for the level applied."""
    if decision.level == "C0":
        return list(questions), []
    if decision.level == "C2":
        return [], list(questions)
    ranked = sorted(questions, key=lambda q: (not q.design_changing, q.confidence))
    blockers = [q for q in ranked if q.design_changing and q.confidence < spec.low_confidence]
    ask = blockers[: spec.c1_max_questions] or ranked[:1]  # C1 always asks at least the least certain point
    return ask, [q for q in questions if q not in ask]


def _assumption_question(text: str) -> str:
    return text.split(":", 1)[0] if ":" in text else text


def corrected(assumptions: list[str], feedback: str) -> list[str]:
    """Assumptions the creator's feedback corrects: referenced by number ("assumption 2", "A2") or by its words."""
    fb = feedback.lower()
    hits = []
    fb_words = set(_words(feedback))
    for i, a in enumerate(assumptions, 1):
        if re.search(rf"\b(assumption\s*#?\s*{i}|a{i})\b", fb):
            hits.append(a)
            continue
        q = _words(_assumption_question(a))
        if q and sum(w in fb_words for w in q) / len(q) >= 0.5:
            hits.append(a)
    return hits


def wilson_lower(hits: float, total: float, z: float) -> float:
    """Lower bound of the Wilson score interval: the hit rate we can be fairly sure of, given how little evidence."""
    if total <= 0:
        return 0.0
    if z <= 0:
        return hits / total
    p = hits / total
    denom = 1 + z * z / total
    centre = p + z * z / (2 * total)
    margin = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5)
    return max(0.0, (centre - margin) / denom)


def record_ticket(
    con: sqlite3.Connection,
    *,
    ticket: str,
    creator: str,
    repo: str,
    work_type: str,
    level: str,
    hits: int,
    total: int,
    corrected_count: int,
    spec: ClarificationSpec,
    now: float,
) -> str:
    """At /approve: store this ticket's evidence, refresh the window and move the level if earned. Returns it."""
    con.execute(
        "INSERT OR REPLACE INTO clarify_history (ticket, creator, repo, work_type, level, hits, total, corrected, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (ticket, creator, repo, work_type, level, hits, total, corrected_count, now),
    )
    rows = con.execute(
        "SELECT * FROM clarify_history WHERE creator = ? AND repo = ? AND work_type = ? ORDER BY at DESC LIMIT ?",
        (creator, repo, work_type, spec.window_tickets),
    ).fetchall()
    w_hits, w_total = sum(r["hits"] for r in rows), sum(r["total"] for r in rows)
    w_corr = sum(r["corrected"] > 0 for r in rows)
    rate = w_hits / w_total if w_total else 0.0
    prof = get(con, creator, repo, work_type, spec, now)
    c1_clean = prof["c1_clean"]
    if level == "C1":
        c1_clean = 0 if corrected_count else c1_clean + 1
    con.execute(
        "UPDATE clarify_profile SET window_hits = ?, window_total = ?, corrected = ?, c1_clean = ?, last_ticket = ?,"
        " last_ticket_at = ? WHERE creator = ? AND repo = ? AND work_type = ?",
        (w_hits, w_total, w_corr, c1_clean, ticket, now, creator, repo, work_type),
    )
    cur = prof["level"]
    if prof["pinned"]:
        return cur
    corr_rate = w_corr / len(rows) if rows else 0.0
    sure = wilson_lower(w_hits, w_total, spec.promotion_confidence_z)  # what promotions are judged on
    why = (
        f"hit rate {rate:.0%} (at least {sure:.0%} with confidence) over {len(rows)} tickets ({w_hits}/{w_total}),"
        f" corrections {w_corr}/{len(rows)}"
    )
    if cur == "C0" and len(rows) >= spec.min_window and sure >= spec.c1_hit_rate:
        if corr_rate < spec.c1_max_correction_rate:
            set_level(con, creator, repo, work_type, "C1", why, now, spec)
    elif cur == "C1":
        if rate < spec.c1_hit_rate:
            step_down(con, creator, repo, work_type, f"below the C1 threshold: {why}", now, spec)
        elif c1_clean >= spec.c2_after_clean_c1 and sure >= spec.c2_hit_rate:
            set_level(con, creator, repo, work_type, "C2", f"{why}, {c1_clean} clean tickets at C1", now, spec)
    elif cur == "C2" and rate < spec.c2_hit_rate:
        step_down(con, creator, repo, work_type, f"below the C2 threshold: {why}", now, spec)
    return get(con, creator, repo, work_type, spec, now)["level"]
