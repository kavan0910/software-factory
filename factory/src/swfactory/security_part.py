"""Which security part this factory uses, and what the factory hands it.

`subsystems.security` in factory.yaml: `builtin` (packages/security, in a database of its own beside the factory's),
`off`, or `package.module:function` for another one that does what swf_records.parts.Security says.

`off` has to be said, and it never reads as safe: a pull request says that nothing was attacked, and a ticket that was
filed for a flaw waits for a person, because nobody can show that the flaw is gone.

The part finds and proves. What touches the outside stays here: whose tracker a flaw may go to, the agents and their
budget, the lessons, and the processes that are started."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from swf_records.parts import Answer, NoAnswer, NoBudget, Security

from . import db, extras, moving, parts, projects
from .harness import AgentOutputInvalid, DailyBudgetExceeded, HarnessContext, make_harness, run_agent
from .lessons import Lessons
from .workspace import Workspace

CHAT = "security-chat"


class SecurityOff(ValueError):
    """This factory has no security part of ours to look after."""


class SecurityUnavailable(RuntimeError):
    """The part that factory.yaml asks for can't be used. Nothing goes on without it."""


def problem(name: str) -> str | None:
    return parts.problem("security", name)


def part(f, con, clock=time.time, harness=None) -> Security | None:
    """The part, or None when it is off. One per connection."""
    name = f.spec.subsystems.security
    if name == "off":
        return None
    kept = vars(con).get("security")
    if kept is None or kept[0] != name:
        if why := problem(name):
            raise SecurityUnavailable(why)
        kept = (name, _builtin(con) if name == "builtin" else _other(f, name))
        vars(con)["security"] = kept
    p = kept[1]
    if name == "builtin":
        _hand_in(p.lab, f, con, clock, harness)
    return p


def builtin(f, con, clock=time.time, harness=None):
    """Our own part, for the pages and commands that look after it. SecurityOff when there is another, or none."""
    if f.spec.subsystems.security != "builtin":
        raise SecurityOff("this factory does not use the built-in Security Lab (subsystems.security)")
    return part(f, con, clock, harness)


def about_a_flaw(con, ticket: str) -> bool:
    """Was this ticket filed for a flaw? Known without the part, from who filed it."""
    row = con.execute("SELECT creator FROM tickets WHERE key = ?", (ticket,)).fetchone()
    signal = con.execute("SELECT signal FROM charter_tickets WHERE ticket = ?", (ticket,)).fetchone()
    return bool((row and row["creator"] == "redteam") or (signal and (signal["signal"] or "").startswith("finding:")))


def nobody_looked(line, t, ctx) -> extras.Check | None:
    """Without the part a fix for a flaw can't be shown to work, so a person says whether it is enough."""
    if line.security is not None or not about_a_flaw(line.con, t.key):
        return None
    hold = (
        "This ticket was filed for a security flaw, and this factory has no security part, so nobody has shown that "
        "the flaw is gone. Is the change enough?"
    )
    return extras.Check("security proof", "not checked", "nobody attacked this change", hold=hold)


extras.CHECKS.append(nobody_looked)


def _other(f, name: str) -> Security:
    try:
        return parts.make("security", name, f.spec, Security)
    except parts.BadPart as e:
        raise SecurityUnavailable(str(e)) from None


def home(con) -> Path | None:
    return moving.home(con, "security")


def _builtin(con):
    from swf_security import Security as Ours
    from swf_security import tables
    from swf_security.lab import Lab

    many = isinstance(con, db.PerThread)  # the console: one connection for each of its threads, here too
    own = (tables.connect_per_thread if many else tables.connect)(home(con) or ":memory:")
    hand_over(con, own)
    nowhere = Path()  # _hand_in fills these in before anything is asked
    return Ours(Lab(con=own, home=nowhere, runs=nowhere, repos=list, code=None))


def _hand_in(lab, f, con, clock, harness) -> None:
    lab.home, lab.runs = f.root / "security", f.path(f.spec.paths.runs)
    lab.repos, lab.settings, lab.clock = lambda: list(f.spec.repos), f.spec.security, clock
    lab.code = Copies(f)
    lab.note = lambda ticket, kind, at, **detail: db.event(con, ticket, kind, at, **detail)
    lab.lesson = lambda text, repo, ticket, finding, now: _lesson(f, con, text, repo, ticket, finding, now)
    lab.start_scan = lab.start_scan or (lambda repo, review: start_scan(f, repo, review))
    if lab.model is None or (harness is not None and lab.model._harness is not harness):
        lab.model = Agents(f, con, clock, harness)
    lab.model.f, lab.model.clock = f, clock


# ------------------------------------------------------------------------------------------------ what it is handed


class Copies:
    """Throwaway worktrees of a repo's main branch (swf_security.lab.Code)."""

    def __init__(self, f):
        self.f, self.ws = f, Workspace(f.path(f.spec.paths.work))

    def throwaway(self, repo: str, key: str) -> Path:
        r = self.f.spec.repos[repo]
        return self.ws.checkout(f"redteam-{key}", r.url, r.default_branch, branch=f"redteam/{key}")

    def edit(self, tree: Path, edits: list) -> None:
        Workspace.apply(tree, edits, [], True)

    def remove(self, repo: str, key: str) -> None:
        self.ws.remove(f"redteam-{key}", self.f.spec.repos[repo].url)


class Agents:
    """The factory's agents, with its prompts, budget and record of runs (swf_records.parts.Model)."""

    def __init__(self, f, con, clock, harness=None):
        self.f, self.con, self.clock, self._harness = f, con, clock, harness
        self._file = moving.file_of(con)
        self._mine = threading.get_ident()

    @property
    def parallel(self) -> bool:
        return self._file is not None  # each thread opens the file for itself; a database in memory can't be shared

    @property
    def harness(self):
        self._harness = self._harness or make_harness(self.f)
        return self._harness

    def ask(self, key: str, role: str, inputs: dict) -> Answer:
        shared = threading.get_ident() == self._mine or isinstance(self.con, db.PerThread) or not self.parallel
        con = self.con if shared else db.connect(self._file)
        try:
            ctx = HarnessContext(self.f, con, self.harness, self.clock)
            stage = CHAT if key == CHAT else role
            out, usage = run_agent(ctx, ticket=key, role=role, stage=stage, inputs=inputs, budgeted=False)
        except AgentOutputInvalid as e:
            raise NoAnswer(str(e)) from e
        except DailyBudgetExceeded as e:
            raise NoBudget(str(e)) from e
        finally:
            if not shared:
                con.close()
        return Answer(out, usage.cost_usd, self.harness.name == "fake")

    def spent(self, keys: list[str], real: bool = False) -> float:
        q = (
            "SELECT COALESCE(sum(cost_usd), 0) FROM runs r WHERE EXISTS (SELECT 1 FROM json_each(?) k"
            " WHERE r.ticket = k.value OR r.ticket LIKE k.value || '-%')"
        )
        return self.con.execute(q + (" AND harness != 'fake'" if real else ""), (json.dumps(keys),)).fetchone()[0]


def _lesson(f, con, text: str, repo: str, ticket: str | None, finding: int, now: float) -> None:
    lid, created = Lessons(con, f.spec.lessons).add(
        text, "implement", now, repo=repo, source_ticket=ticket, why=f"security finding {finding}"
    )
    if created:
        db.event(con, ticket, "security_lesson", now, lesson=lid, finding=finding)


class Desk:
    """A flaw the red team proved, as a ticket in the factory's own project (swf_security.lab.Desk)."""

    def __init__(self, f, tracker, notify: Callable | None = None):
        self.f, self.tracker, self.notify = f, tracker, notify

    def file(self, title: str, body: str, severity: str, repo: str, exercise: bool) -> tuple[str | None, str]:
        project = self.f.spec.tracker.projects[0]
        public = getattr(self.tracker, "public", None)
        if public and public(project):  # a working exploit must not be posted where everyone can read it
            why = "the issue repo is public: report this one privately"
            if self.notify:
                self.notify(f"Red team: {severity}, not filed", f"{title}: {why}")
            return None, why
        issue = self.tracker.create(
            project,
            f"[{severity.capitalize()}] {title}",
            body,
            "redteam",
            "Bug",
            assignee=None if exercise else self.tracker.bot,
            priority=severity,
        )
        if self.notify:
            # a drill's bug is filed but never taken in, so there is no ticket page to link to
            self.notify(f"Red team: {severity} {issue.key}", title, ticket=None if exercise else issue.key)
        return issue.key, ""


def file_ticket(f, con, tracker, fid: int, access: projects.Access | None = None) -> str:
    """Make a finding of the source review a ticket for the line, in a project that uses its repo and where `access` may
    file one (None: anywhere). Refused on a public issue repo: the flaw is not fixed yet."""
    from swf_security import source_review

    lab = builtin(f, con).lab
    t = source_review.to_file(lab.con, fid)
    project = projects.tracker_key_for(con, access or projects.Access(everything=True), t["repo"])
    if project is None:  # never another project's tracker: that would show the flaw to the wrong people
        raise ValueError(f"no project of yours that uses {t['repo']} has a ticket key. An admin can add one.")
    public = getattr(tracker, "public", None)
    if public and public(project):
        raise ValueError("the issue repo is public: report this one privately")
    title = f"[{t['severity'].capitalize()}] {t['title']}"
    issue = tracker.create(project, title, t["body"], "redteam", "Bug", assignee=tracker.bot, priority=t["severity"])
    db.set_control(con, f"repo:{issue.key}", t["repo"])  # intake: this repo, not the project's first one
    source_review.filed(lab, fid, issue.key)
    return issue.key


def start_scan(f, repo: str, review: bool) -> subprocess.Popen:
    """In its own process: a scan takes minutes, and the line must not wait for it."""
    cmd = [sys.executable, "-m", "swfactory.cli", "--root", str(f.root), "security", "scan", "--repo", repo]
    cmd += ["--max-usd", str(f.spec.security.scan_max_usd)] if review else ["--no-review"]
    log = f.path(f.spec.paths.runs) / "security-scan.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(cmd, stdout=out, stderr=out, stdin=subprocess.DEVNULL, env=os.environ.copy())


# ------------------------------------------------------------------------------------------------ the rows from before


def _retests(con, own) -> None:
    """What each finding's last retest said was only in the factory's events."""
    q = (
        "SELECT json_extract(detail, '$.finding') AS finding, json_extract(detail, '$.outcome') AS outcome, at"
        " FROM events WHERE kind = 'redteam_verified' ORDER BY id"
    )
    for r in con.execute(q):
        works = {"reproduced": 1, "blocked": 0}.get(r["outcome"])
        own.execute(
            "UPDATE redteam_findings SET still_works = ?, checked_at = ? WHERE id = ?", (works, r["at"], r["finding"])
        )


ROWS = moving.Rows(
    "security",
    (
        "redteam_campaigns",
        "redteam_findings",
        "redteam_ops",
        "security_checks",
        "source_scans",
        "source_parts",
        "source_findings",
    ),
    controls=("security_scan_wanted", "security_scan_queue", "security_scan_at:*"),
    after=_retests,
)


def hand_over(con, own) -> bool:
    try:
        return moving.hand_over(con, own, ROWS)
    except moving.CantMove as e:
        raise SecurityUnavailable(str(e)) from None
