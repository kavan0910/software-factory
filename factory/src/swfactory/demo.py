"""Demo readiness (Phase 6): an isolated demo instance, seeded history, the golden ticket and timed rehearsals.

The demo never touches the live line or GitHub. `FACTORY_INSTANCE=<dir>` gives it its own state DB, tracker, runs
and worktrees, and its overlay points the pilot repo at a bare copy in the instance (`origin.git`), with PRs kept by
a file-backed local Git host. Merges are real git merges into that copy (`factory demo merge KEY`). Everything else
is the real line: the Docker sandbox, the pilot's suites, E2E and perf, the release lane and the canary.

    FACTORY_INSTANCE=.factory-demo.nosync factory demo init      # bare copy of the pilot + overlay
    FACTORY_INSTANCE=.factory-demo.nosync factory demo seed      # history for the dashboards (fake clock, days)
    FACTORY_INSTANCE=.factory-demo.nosync factory console --run --port 8788
    factory demo rehearse --runs 2                               # the golden run, twice, each in a fresh instance
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from . import db

GOLDEN = (
    "Export a project's tasks as CSV",
    "People want to download a project's tasks as a CSV file to share them or open them in a spreadsheet.",
)
ANSWERS = "\n".join(f"{i}. yes" for i in range(1, 6))
SEEDS = [  # (title, description, what happens) over the seeded days
    (
        "Task titles keep surrounding spaces",
        "A title typed as '  Plan  ' is stored with the spaces. It should be trimmed, and a blank title rejected.",
        "merge",
    ),
    (
        "List the task summary endpoint in the README",
        "The API overview table is missing the task summary endpoint.",
        "merge",
    ),
    (
        "Cover task due dates in the API tests",
        "There are no tests for due dates: round trip, clearing and an invalid date.",
        "merge",
    ),
    ("Make the task list better", "It just doesn't feel right.", "wait"),  # ambiguous: blocks after 72 h
    ("Rewrite the entire app in Rust", "A complete redesign of the whole app.", "rejected"),  # unsplittable
    (
        "Add task labels, label filters and label colours",
        "People want to tag tasks with labels, filter by them and colour them.",
        "mission",
    ),  # waits for /approve-mission
]


def overlay(origin: Path) -> dict:
    return {
        "repos": {"pilot-tasktracker": {"url": str(origin), "default_branch": "main"}},
        "tracker": {"kind": "local"},
        "githost": {"kind": "local"},
        "release": {"enabled": True, "staging": "docker", "journeys": 6},
        "enable": {"charters": ["sentry-clean"]},
    }


def init(inst: Path, source_url: str) -> dict:
    inst.mkdir(parents=True, exist_ok=True)
    origin = inst / "origin.git"
    if not origin.exists():
        subprocess.run(["git", "clone", "-q", "--bare", source_url, str(origin)], check=True, timeout=600)
    (inst / "overlay.yaml").write_text(
        "# The demo instance: its own state, a bare copy of the pilot as origin, PRs kept locally.\n"
        + yaml.safe_dump(overlay(origin), sort_keys=False)
    )
    return {"instance": str(inst), "origin": str(origin)}


def merge(f, con, key: str) -> dict:
    """A person merges the ticket's PR in the demo: a real merge of its branch into the bare origin."""
    from .githost import make_githost
    from .workspace import branch_for

    gh = make_githost(f)
    gh._load()
    branch = branch_for(key)
    n, pr = next(((n, p) for n, p in gh.prs.items() if p["branch"] == branch and p["state"] == "OPEN"), (None, None))
    if pr is None:
        return {"ok": False, "error": f"no open PR for {key}"}
    origin = f.spec.repos[next(iter(f.spec.repos))].url
    with tempfile.TemporaryDirectory() as tmp:

        def git(*a):
            subprocess.run(["git", *a], cwd=tmp, check=True, capture_output=True)

        git("clone", "-q", origin, ".")
        git("fetch", "-q", "origin", branch)
        git(
            "-c",
            "user.name=Demo Reviewer",
            "-c",
            "user.email=demo@example.com",
            "merge",
            "-q",
            "--no-ff",
            "-m",
            f"Merge {key} (#{n})",
            "FETCH_HEAD",
        )
        git("push", "-q", "origin", "main")
        merge_sha = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=tmp, check=True, capture_output=True, text=True
        ).stdout.strip()
    pr["review"], pr["state"], pr["merge_sha"] = "APPROVED", "MERGED", merge_sha
    gh._save()
    db.set_control(con, "wake", "1")
    return {"ok": True, "pr": n, "key": key}


class Driver:
    """Drives tickets through the line like a person would (answers, approvals, merges), on a given clock."""

    def __init__(self, orch, log=print):
        self.o, self.log = orch, log

    def tick(self, n: int = 1) -> None:
        for _ in range(n):
            self.o.tick()

    def answer_waits(self, key: str) -> None:
        t = self.o.ticket(key)
        if t.state == "awaiting-creator":
            self.o.tracker.add_comment(key, ANSWERS, author=t.creator)
        elif t.state == "awaiting-approval":
            self.o.tracker.add_comment(key, "/approve", author=t.creator)
        elif t.state == "awaiting-plan-approval":
            self.o.tracker.add_comment(key, "/approve-plan", author=t.creator)

    def to(self, key: str, states: tuple[str, ...], answer: bool = True, limit: int = 80) -> str:
        for _ in range(limit):
            if self.o.con.execute("SELECT 1 FROM tickets WHERE key = ?", (key,)).fetchone() is None:
                self.tick()  # not picked up yet
                continue
            st = self.o.ticket(key).state
            if st in states:
                return st
            if answer:
                self.answer_waits(key)
            self.tick()
            if self.o.ticket(key).state == st and st not in (
                "awaiting-creator",
                "awaiting-approval",
                "awaiting-plan-approval",
            ):
                time.sleep(1)
        return self.o.ticket(key).state


def seed(orch, clock_offset: dict, log=print) -> dict:
    """History for the dashboards: tickets over ~10 seeded days (the clock is moved forward between them)."""
    from .sentry import LocalSentry

    d = Driver(orch, log)
    hour = 3600.0
    out = {}
    for title, desc, what in SEEDS:
        key = orch.tracker.create(
            "FACT",
            title,
            desc,
            "alice",
            "Story" if what != "merge" or "README" in title else "Bug",
            assignee=orch.f.spec.tracker.bot,
        ).key
        log(f"seed {key}: {title} ({what})")
        if what == "merge":
            st = d.to(key, ("awaiting-review", "escalated", "rejected"))
            clock_offset["s"] += 20 * hour
            if st == "awaiting-review":
                merge(orch.f, orch.con, key)
                d.to(key, ("monitor", "done", "escalated"), answer=False)
        elif what == "wait":
            d.to(key, ("awaiting-creator",), answer=False)
            clock_offset["s"] += 80 * hour  # no reply: blocked after 72 h
            d.tick()
        elif what == "rejected":
            d.to(key, ("rejected",), answer=False)
        elif what == "mission":
            d.to(key, ("awaiting-mission-approval", "rejected"), answer=False)
        out[key] = orch.ticket(key).state
        clock_offset["s"] += 6 * hour
    # A charter's heartbeat files a fix for a Sentry issue (stand-in); the ticket waits for its owner's answers.
    LocalSentry(orch.con, orch.f.spec.sentry.project, orch.clock).add(
        "TypeError: 'NoneType' object is not subscriptable", "app.services.tasks.summary"
    )
    orch.charters_tick()
    d.tick()
    for r in orch.con.execute("SELECT ticket FROM charter_tickets"):
        out[r["ticket"]] = (
            orch.ticket(r["ticket"]).state
            if orch.con.execute("SELECT 1 FROM tickets WHERE key = ?", (r["ticket"],)).fetchone()
            else "filed"
        )
    return out


def rehearse(root: Path, inst: Path, source_url: str, log=print) -> dict:
    """One full golden run in a fresh instance, timed step by step. Clean = every step reached, no handler errors,
    the sealed scenario caught the first attempt, and the whole run took under 20 minutes."""
    import os

    from .config import load_factory
    from .harness import make_harness
    from .orchestrator import Orchestrator
    from .release import exercise
    from .tracker import make_tracker

    t0 = time.monotonic()
    steps: list[dict] = []

    def mark(name: str, **kw) -> None:
        steps.append({"step": name, "t_s": round(time.monotonic() - t0, 1), **kw})
        log(f"[{steps[-1]['t_s']:>6}s] {name} {kw or ''}")

    init(inst, source_url)
    os.environ["FACTORY_INSTANCE"] = str(inst)
    f = load_factory(root)
    con = db.connect(f.path(f.spec.paths.state_db))
    orch = Orchestrator(f, con, make_tracker(f), make_harness(f))
    d = Driver(orch, log)
    key = orch.tracker.create("FACT", *GOLDEN, "alice", "Story", assignee=f.spec.tracker.bot).key
    mark("ticket created", key=key)
    d.to(key, ("awaiting-creator",), answer=False)
    q = [c.body for c in orch.tracker.comments(key) if c.author == f.spec.tracker.bot]
    mark("questions posted", questions=len(re.findall(r"(?m)^\s*\d+\.", q[-1])) if q else 0)
    d.to(key, ("awaiting-approval",))
    mark("spec posted")
    d.to(key, ("awaiting-plan-approval",))
    mark("plan posted")
    st = d.to(key, ("awaiting-review", "escalated"))
    v = orch.ticket(key).flags.get("verify", {})
    runs_dir = f.path(f.spec.paths.runs) / key
    v1 = json.loads((runs_dir / "verify-1.json").read_text()) if (runs_dir / "verify-1.json").exists() else {}
    mark(
        "PR opened" if st == "awaiting-review" else f"stopped at {st}",
        sealed_first=v1.get("sealed", {}),
        sealed_last=v.get("sealed", {}),
        suites=[(s["name"], s["ok"]) for s in v.get("suites", [])],
    )
    if st == "awaiting-review":
        merge(f, con, key)
        mark("merged by a person (local origin)")
        st = d.to(key, ("monitor", "done", "escalated"), answer=False)
        rel = con.execute("SELECT status, requests, error_rate FROM releases WHERE ticket = ?", (key,)).fetchone()
        mark(f"release {rel['status'] if rel else 'none'}", state=st, requests=rel["requests"] if rel else None)
    drill = exercise(f, orch.workspace, "bad-summary", 6)
    mark(f"canary drill: {drill.get('decision')}", errors=drill.get("canary", {}).get("error_rate"))
    errors = [dict(e) for e in con.execute("SELECT kind, detail FROM events WHERE kind = 'handler_error'")]
    total = round(time.monotonic() - t0, 1)
    caught = v1.get("sealed", {}).get("passed", 1) < v1.get("sealed", {}).get("total", 0)
    clean = not errors and st == "monitor" and caught and drill.get("decision") == "rolled back" and total < 1200
    out = {
        "instance": str(inst),
        "ticket": key,
        "clean": clean,
        "total_s": total,
        "sealed_caught": caught,
        "handler_errors": errors,
        "steps": steps,
    }
    (inst / "rehearsal.json").write_text(json.dumps(out, indent=2, default=str))
    return out
