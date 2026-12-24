"""Decisions people made about a project's code, so that an agent that only sees the code does not extend a stop-gap.

    proposed   anyone may write one, an agent too; it changes nothing
    active     a person (a project manager or an admin) made it so
    superseded another decision took its place
    retired    a person ended it, or turned the proposal down

A temporary one also says what should replace it (`target`) and when to look again: a date (`review_by`), a condition
(`review_when`) or both. Past its date it is overdue, and it still holds: only a person ends a decision.

Which decisions a plan touches is worked out here from the plan's files, never taken from what the model says. A plan
that touches a temporary one always waits for a person, with the question in plain words: the code does X, the goal is
Y, continue or refactor? What the Lead answered is shown as its advice.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from fnmatch import fnmatchcase

from swf_base.sqlite import event, transaction

from . import tables
from .detect import line_of_text

STATUSES = ("proposed", "active", "superseded", "retired")
MCP = "an agent, over MCP"  # who proposed it, when no person did
MAX_OPEN_PROPOSALS = 20  # by agents, per project: one in a loop must not bury the ones people wrote, nor stop people


class DecisionError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _today(now: float) -> str:
    return dt.datetime.fromtimestamp(now, dt.UTC).date().isoformat()


def _view(r: sqlite3.Row, now: float) -> dict:
    d = dict(r)
    d["paths"] = json.loads(d.pop("paths_json"))
    d["temporary"] = bool(d["temporary"])
    d["overdue"] = d["status"] == "active" and bool(d["review_by"]) and d["review_by"] < _today(now)
    return d


def listed(con: sqlite3.Connection, project: str | None, now: float, status: str = "") -> list[dict]:
    if status and status not in STATUSES:
        raise DecisionError(f"the status must be one of: {', '.join(STATUSES)}")
    rows = con.execute(
        "SELECT * FROM decisions WHERE project = ? AND (? = '' OR status = ?)"
        " ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'proposed' THEN 1 ELSE 2 END, id DESC",
        (project, status, status),
    )
    return [_view(r, now) for r in rows]


def get(con: sqlite3.Connection, project: str, did: int, now: float) -> dict:
    """404 for one in another project: its number says nothing."""
    r = con.execute("SELECT * FROM decisions WHERE id = ? AND project = ?", (did, project)).fetchone()
    if r is None:
        raise DecisionError("no such decision in this project", 404)
    return _view(r, now)


def _glob(raw: str) -> str:
    g = raw.strip().removeprefix("./")
    if not g or len(g) > 200 or g.startswith("/") or ".." in g.split("/") or "\\" in g or not g.isprintable():
        raise DecisionError(f"'{line_of_text(raw, 80)}' is not a path in the repo, such as src/auth/** or app/db.py")
    return g + "**" if g.endswith("/") else g


def propose(
    con: sqlite3.Connection,
    project: str,
    *,
    title: str,
    context: str,
    by: str,
    now: float,
    repo: str = "",
    temporary: bool = False,
    target: str = "",
    review_by: str = "",
    review_when: str = "",
    paths: list[str] | None = None,
    supersedes: int | None = None,
) -> dict:
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone():
        raise DecisionError("no such project", 404)
    title, context, target = line_of_text(title, 160), line_of_text(context, 1500), line_of_text(target, 1000)
    review_when, review_by = line_of_text(review_when, 300), review_by.strip()
    if len(title) < 3 or len(context) < 10:
        raise DecisionError("give the decision a title, and say in a sentence what the code does today and why")
    if repo and repo not in tables.repos_of(con, project):
        raise DecisionError(f"this project has no repo called '{line_of_text(repo, 60)}'")
    if temporary and not target:
        raise DecisionError("a temporary decision needs its target: what should replace it")
    if temporary and not (review_by or review_when):
        raise DecisionError("a temporary decision needs a date or a condition to look at it again")
    if not temporary and (target or review_by or review_when):
        raise DecisionError("a target, a review date or a condition is only for a temporary decision")
    if review_by:
        try:
            review_by = dt.date.fromisoformat(review_by).isoformat()
        except ValueError:
            raise DecisionError("write the review date as 2027-03-31") from None
    globs = list(dict.fromkeys(_glob(p) for p in paths or [] if p.strip()))
    if len(globs) > 30:
        raise DecisionError("30 paths at most: use a pattern such as src/auth/**")
    if supersedes is not None and get(con, project, supersedes, now)["status"] != "active":
        raise DecisionError("only an active decision can be superseded")
    waiting = "SELECT COUNT(*) FROM decisions WHERE project = ? AND status = 'proposed' AND proposed_by = ?"
    if by == MCP and (n := con.execute(waiting, (project, MCP)).fetchone()[0]) >= MAX_OPEN_PROPOSALS:
        raise DecisionError(f"{n} proposals by agents are already waiting for a person in this project", 409)
    cur = con.execute(
        "INSERT INTO decisions (project, repo, title, context, temporary, target, review_by, review_when, paths_json,"
        " supersedes, proposed_by, proposed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (project, repo or None, title, context, int(temporary), target, review_by or None, review_when,
         json.dumps(globs), supersedes, line_of_text(by, 120), now),
    )  # fmt: skip
    event(con, None, "decision_proposed", now, decision=cur.lastrowid, project=project, by=by)
    return get(con, project, cur.lastrowid, now)


def activate(con: sqlite3.Connection, project: str, did: int, by: str, now: float) -> dict:
    """A person's act: the callers (console, CLI) see to who. No agent and no MCP tool reaches this."""
    with transaction(con):
        d = get(con, project, did, now)
        if d["status"] != "proposed":
            raise DecisionError(f"decision {did} is already {d['status']}", 409)
        if d["supersedes"]:
            done = con.execute(
                "UPDATE decisions SET status = 'superseded', closed_by = ?, closed_at = ?, closed_why = ?"
                " WHERE id = ? AND project = ? AND status = 'active'",
                (by, now, f"replaced by decision {did}", d["supersedes"], project),
            )
            if not done.rowcount:
                raise DecisionError(f"decision {d['supersedes']}, which this one replaces, is no longer active", 409)
        con.execute(
            "UPDATE decisions SET status = 'active', decided_by = ?, decided_at = ? WHERE id = ?", (by, now, did)
        )
        event(con, None, "decision_active", now, decision=did, project=project, by=by)
    return get(con, project, did, now)


def retire(con: sqlite3.Connection, project: str, did: int, by: str, now: float, why: str = "") -> dict:
    with transaction(con):
        d = get(con, project, did, now)
        if d["status"] not in ("proposed", "active"):
            raise DecisionError(f"decision {did} is already {d['status']}", 409)
        con.execute(
            "UPDATE decisions SET status = 'retired', closed_by = ?, closed_at = ?, closed_why = ? WHERE id = ?",
            (by, now, line_of_text(why, 300), did),
        )
        event(con, None, "decision_retired", now, decision=did, project=project, by=by)
    return get(con, project, did, now)


# ------------------------------------------------------------------------------------------------ against a plan


def _norm(path: str) -> str:
    return "/".join(p for p in path.strip().replace("\\", "/").split("/") if p not in ("", ".")).casefold()


def touches(d: dict, files: list[str] | None) -> bool:
    """Does work on these files touch the decision? `None`: nobody said which files, so it may. A file and a glob match
    in both directions, since a plan may name a folder."""
    if not d["paths"] or files is None:
        return True
    names, globs = [_norm(f) for f in files], [g.casefold() for g in d["paths"]]
    fits = lambda n, g: fnmatchcase(n, g) or fnmatchcase(n, g.removesuffix("/**")) or g.startswith(n + "/")  # noqa: E731
    return any(n and fits(n, g) for n in names for g in globs)


def matching(
    con: sqlite3.Connection, project: str | None, repo: str, files: list[str] | None, now: float
) -> list[dict]:
    """The active decisions of this project that work on these files of the repo touches."""
    mine = [d for d in listed(con, project, now, "active") if d["repo"] in (None, repo)]
    return [d for d in mine if touches(d, files)]


def planned_files(plan) -> list[str] | None:
    """The files the plan's work changes; None when a step that writes code does not say."""
    steps = [s for s in plan.subtasks if s.owner == "dev"] or list(plan.subtasks)
    named = [f for s in plan.subtasks for f in s.files if f.strip(" ./*")]
    return named if named and all(s.files for s in steps) else None


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?", "…")) else text + "."


def _due(d: dict) -> str:
    if d["overdue"]:
        return f"temporary, and its review was due on {d['review_by']}"
    when = " or ".join(x for x in (f"on {d['review_by']}" if d["review_by"] else "", d["review_when"]) if x)
    return f"temporary, to be looked at again {when}" if d["review_by"] else f"temporary, until: {when}"


def label(d: dict) -> str:
    return f'Decision {d["id"]}, "{d["title"]}"'


def questions(con: sqlite3.Connection, project: str | None, repo: str, plan, now: float) -> list[str]:
    """What a person must decide before this plan goes on. Empty: no decision stands in its way."""
    files, out = planned_files(plan), []
    answers: dict[str, list] = {}
    for a in plan.decisions:
        answers.setdefault(str(a.decision), []).append(a)
    for d in matching(con, project, repo, files, now):
        said = answers.get(str(d["id"]), [])
        choices = {a.answer for a in said}
        why = _sentence(line_of_text(said[0].why, 300)) if len(choices) == 1 and said[0].why.strip() else ""
        if not d["temporary"]:
            if "move" in choices:
                out.append(
                    f"{label(d)} is in force: {_sentence(d['context'])} This plan goes against it. {why}"
                    " Go against the decision, or keep to it?".replace("  ", " ")
                )
            continue
        if choices == {"follow"}:
            advice = f"The Lead would keep building on it for now. {why}"
        elif choices == {"move"}:
            advice = f"The Lead would move to the goal in this ticket. {why}"
        elif choices:
            advice = "The Lead gave two answers that contradict each other."
        else:
            advice = "The plan does not say which of the two it does."
        if files is None and d["paths"]:
            advice += " The plan does not list its files, so it may or may not touch this."
        out.append(
            f"{label(d)} is {_due(d)}. The code today: {_sentence(d['context'])} The goal: {_sentence(d['target'])}"
            f" {advice.strip()} Continue on the temporary design, or refactor to the goal first?"
        )
    return out


def as_input(d: dict) -> dict:
    """A decision as an agent reads it."""
    out = {"id": d["id"], "title": d["title"], "today": d["context"], "applies_to": d["paths"] or "the whole repo"}
    if d["temporary"]:
        out |= {"temporary": True, "goal": d["target"], "review": d["review_by"] or d["review_when"]}
    return out | ({"overdue": True} if d["overdue"] else {})
