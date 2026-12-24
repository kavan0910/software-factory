"""The orchestrator (layer 05): runs stages/blueprint.yaml as an enforced state graph.

Each `tick()` polls the tracker (code only, no model) and advances every active ticket through its state handler.
All state lives in SQLite, every tracker comment is posted idempotently, and each handler only acts on data it has
not acted on before, so a crash, sleep or restart resumes cleanly. Only the orchestrator writes to the tracker.

    orch = Orchestrator(factory, con, tracker, harness)
    orch.tick()
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import socket
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

import httpx
from swf_records.parts import Request, Subject
from swf_records.plans import plan_from, spec_of, steps_of

from . import (
    alerts,
    brevity,
    clarify,
    db,
    design,
    execution_part,
    extras,
    forecast,
    knowledge_line,
    knowledge_part,
    planning_part,
    projects,
    records,
    retry,
    scoring,
    security_part,
    trust,
)
from . import artifacts as A
from . import flags as feature_flags
from . import hooks as H
from .build import BuildHandlers
from .charters import CharterHandlers
from .config import Factory
from .githost import GitHost, make_githost
from .harness import DailyBudgetExceeded, HarnessContext, OverBudget, run_agent
from .harness.base import Harness
from .lessons import Lessons
from .missions import MissionHandlers
from .recipes import RecipeHandlers
from .release import ReleaseHandlers
from .runner import DockerRunner, LocalRunner, Runner
from .schemas import Plan, Questions, Retro, Spec
from .tracker.base import STATUS_FOR_STATE, Comment, Tracker, TrackerUnavailable
from .workspace import Workspace, branch_for

HANDOFF_DIR = ".factory-handoff"

HUMAN_WAIT_STATES = ("awaiting-creator", "awaiting-approval", "awaiting-plan-approval", "awaiting-mission-approval")
EDITABLE_STATES = ("intake", "clarify", "awaiting-creator", "spec", "awaiting-approval")  # before the spec is approved
# Leaving one of these settles a plan, a change or a release: other tools get the new record (records.py).
RECORDED_AFTER = ("awaiting-plan-approval", "pr", "deploy", "canary")
CLAIM_TTL_S = 1800  # a worker's claim on a ticket; a crashed worker's claim lapses after this
MAX_STEPS_PER_TICK = 8


class IllegalTransition(RuntimeError):
    pass


class HookBlocked(RuntimeError):
    """A blocking hook failed: the transition did not happen. The pending move is kept in flags['hook_block']."""


class TicketFlags(TypedDict, total=False):
    """Every per-ticket flag the line reads or writes (MNT-1). Stored as JSON in tickets.flags_json, so this is a
    description for readers and type checkers, not a schema: unknown keys still load. Add a key here when you add
    one to the code."""

    answers: Any
    approved_by: str
    assumptions_corrected: list
    assumptions_posted: list
    assumptions_review_traced: list
    blocked_from: str
    budget_hard: float
    change_summary: str
    changed: list[str]
    charter: str
    chore: bool
    clarify_level: str
    clarify_override: str
    clarify_profile_level: str
    clarify_reason: str
    clarify_triggers: list[str]
    draft: bool
    error: Any
    evidence: list[dict]
    failed_checks: list
    first_review_at: float
    fix_request: Any
    fix_seen: list[str]
    handoff: Any
    hook_block: Any
    hook_retry: Any
    human_edited: bool
    incident: Any
    installed: bool
    merge_sha: str | None
    merged_at: float
    mission: Any
    mission_approved_by: str | None
    mission_context: Any
    mission_feedback: str
    mission_plan: Any
    mission_sealed: bool
    mission_version: int
    modules: list[str]
    monitor_checked_at: float
    needs_sensitive: list[str]
    plan_feedback: str | None
    plan_gate: str
    forecast: dict  # what finished tickets like this one cost, as its approver saw it (forecast.py)
    catch_up: dict | None  # main merged into the branch, not committed yet (catchup.py)
    catch_ups: int
    catch_up_note: str | None
    main_seen: str
    plan_holds: list[str]  # why a person must approve this plan (extras.py)
    plan_breaks: dict[str, list[str]]  # routes the plan breaks on purpose -> the callers the approver was told of
    check_holds: list[str]  # what a check asked a person to decide, waiting on them
    accepted_holds: list[str]  # decided: the same finding does not stop this ticket again
    plan_level: str
    plan_revisions: int
    plan_trusted: str
    plan_version: int
    pr: Any
    pr_closed: float
    preapproved: str
    profile_base: str
    profile_sha: str
    recipe_applied: Any
    release: int
    report_summary: str
    retro_done: bool
    reverted: bool
    review_comments: list[str]
    review_rounds: int
    review_seen: int
    rework: int
    rolled_back: bool
    scored_merged: bool
    security_closed: bool  # this ticket's own finding is proven gone from main (or it has none)
    sealed: Any
    sensitive: Any
    show_full: list[str]
    spec_feedback: str
    given_plan: dict  # a plan record somebody brought (planning_part.py)
    given_by: str
    spec_version: int
    tests_added: list[str]
    tpm_note: str
    trust_demoted_for_review: bool
    unanswered: list
    unanswered_assumed: list
    verify: Any


@dataclass
class Ticket:
    row: sqlite3.Row

    def __getattr__(self, k):
        return self.row[k]

    @property
    def flags(self) -> TicketFlags:
        return json.loads(self.row["flags_json"] or "{}")


class Orchestrator(BuildHandlers, MissionHandlers, CharterHandlers, ReleaseHandlers, RecipeHandlers):
    def __init__(
        self,
        factory: Factory,
        con: sqlite3.Connection,
        tracker: Tracker,
        harness: Harness,
        clock=time.time,
        notify=None,  # alerts.Alerts, or any callable(title, message, kind=, ticket=)
        workspace: Workspace | None = None,
        runner: Runner | None = None,
        githost: GitHost | None = None,
    ):
        self.f, self.con, self.tracker, self.clock, self.notify = factory, con, tracker, clock, notify
        self.workspace = workspace or Workspace(factory.path(factory.spec.paths.work))
        rs = factory.spec.runner
        self.runner = runner or (
            DockerRunner(factory.path(rs.sandbox), rs.cpus, rs.memory) if rs.kind == "docker" else LocalRunner()
        )
        self.githost = githost or make_githost(factory)
        self.ctx = HarnessContext(factory=factory, con=con, harness=harness, clock=clock)
        self.bp = factory.blueprint
        self.pol = factory.blueprint.policies
        projects.seed_default(con, factory.spec)
        # A part that can't be loaded stops the factory here, not in the middle of a ticket.
        _ = self.knowledge, self.security, self.planning, self.staging, self.building
        self.lessons = Lessons(con, factory.spec.lessons)
        # Builds another Orchestrator (own DB connection and tracker) for a worker thread; set by the CLI for a
        # file-backed runner. Without it the line stays serial whatever `concurrency` says.
        self.spawn = None
        self._intake_said: dict[str, str] = {}  # what intake last reported per issue or repo, so it is said once

    @property
    def knowledge(self):
        """The knowledge part, up to date with the projects; None when it is off (knowledge_part.py)."""
        return knowledge_part.part(self.f, self.con, self.clock)

    @property
    def security(self):
        """The security part; None when it is off (security_part.py)."""
        return security_part.part(self.f, self.con, self.clock, self.ctx.harness)

    @property
    def planning(self):
        """The planning part; None when it is off (planning_part.py)."""
        return planning_part.part(self.f)

    @property
    def building(self):
        """The execution part; None when it is off (execution_part.py)."""
        return execution_part.part(self.f)

    # ------------------------------------------------------------------ loop

    def tick(self) -> dict:
        """One poll + advance. Only one process ticks at a time (a lease in the state DB), so the runner, the console
        and the MCP server can share the line without running an agent twice."""
        if db.get_control(self.con, "paused") == "1":
            return {"paused": True}
        with self.lease() as holder:
            if holder:
                return {"busy": holder}
            stop = threading.Event()
            renewer = self._renewer(stop)
            try:
                return self._tick()
            finally:
                stop.set()
                if renewer:
                    renewer.join(timeout=5)

    def _renewer(self, stop: threading.Event):
        """A single step can outlast the lease (a verify with perf runs several 15-minute commands), so while a tick
        runs a small thread on its own connection renews the lease and the heartbeat every 10 s (the console calls a
        runner live while its heartbeat is under 30 s old)."""
        files = [r["file"] for r in self.con.execute("PRAGMA database_list") if r["name"] == "main"]
        if not files or not files[0]:
            return None  # an in-memory DB (tests): renewal between steps is enough

        def run():
            con = db.connect(files[0])
            while not stop.wait(10):
                db.acquire_lease(con, "tick", self.owner, time.time())
                db.set_control(con, "runner_heartbeat", str(time.time()))
            con.close()

        t = threading.Thread(target=run, daemon=True, name="tick-lease")
        t.start()
        return t

    @property
    def owner(self) -> str:
        return f"{socket.gethostname()}:{os.getpid()}:{id(self)}"

    @contextlib.contextmanager
    def lease(self, wait_s: float = 0):
        """Hold the line's tick lease (waiting up to wait_s for it). Yields the other holder when it is taken."""
        deadline = time.time() + wait_s
        while True:
            holder = db.acquire_lease(self.con, "tick", self.owner, self.clock())
            if not holder or time.time() >= deadline:
                break
            time.sleep(0.5)
        try:
            yield holder
        finally:
            if not holder:
                db.release_lease(self.con, "tick", self.owner)

    def alive(self) -> None:
        """During a long tick (a Docker build takes minutes): renew the lease and show the runner is alive."""
        db.acquire_lease(self.con, "tick", self.owner, self.clock())
        db.set_control(self.con, "runner_heartbeat", str(time.time()))

    def _tick(self) -> dict:
        self._comments, self._metrics = {}, None  # per-tick caches (PERF-1)
        delay = float(db.get_control(self.con, "step_delay", "0") or 0)  # demo pacing; 0 in normal runs
        try:
            new = self.intake()
        except (TrackerUnavailable, ConnectionError, TimeoutError, httpx.HTTPError) as e:
            # The runner must outlive a tracker that is down: new issues wait, and tickets already on the line go on,
            # each backing off itself. Only our own error's text is kept (another could quote a request).
            why = str(e) if isinstance(e, TrackerUnavailable) else type(e).__name__
            self._intake_note("tracker_unavailable", {"": why})
            new = []
        try:
            self.charters_tick()  # standing goals on their heartbeat; the tickets they file are picked up next intake
            self.recipes_tick()  # chores on their schedule (the chore lane)
            self.security_tick()  # source scans, each in its own process
            knowledge_line.tick(self)  # wiki pages in their own process, and the system map when a branch moved
        except DailyBudgetExceeded:  # the line is now paused (COST-1); stop this tick here
            return {"new": new, "advanced": 0, "paused": "daily budget"}
        feature_flags.tick(self)  # one step for each flag on its way
        rows = self.con.execute("SELECT key, state FROM tickets WHERE paused = 0 ORDER BY created_at").fetchall()
        keys = [r["key"] for r in rows if not self.bp.states[r["state"]].terminal]
        workers = min(self.f.spec.concurrency, len(keys)) if self.spawn else 1
        if workers > 1:
            return {"new": new, "advanced": self._advance_parallel(keys, workers, delay)}
        advanced = 0
        for key in keys:
            try:
                advanced += self.advance(key, delay)
            except DailyBudgetExceeded:  # the line is now paused (COST-1); stop this tick here
                return {"new": new, "advanced": advanced, "paused": "daily budget"}
        return {"new": new, "advanced": advanced}

    def _advance_parallel(self, keys: list[str], workers: int, delay: float) -> int:
        """SCL-1: N worker threads, each with its own Orchestrator; a ticket is claimed under an expiring lease, so a
        long verify on one ticket no longer holds up replies and approvals on the others."""
        import queue
        import threading

        todo: queue.Queue = queue.Queue()
        for k in keys:
            todo.put(k)
        total, stop, lock = [0], threading.Event(), threading.Lock()

        def work(i: int) -> None:
            try:
                orch = self.spawn()  # own connection and tracker; it never holds the tick lease, this runner does
            except Exception as e:  # noqa: BLE001 - recorded; the other workers carry on and this tick still ends
                with lock:
                    db.event(self.con, None, "worker_error", self.clock(), worker=i, error=f"{type(e).__name__}: {e}")
                return
            me = f"{self.owner}#{i}"
            try:
                while not stop.is_set():
                    try:
                        key = todo.get_nowait()
                    except queue.Empty:
                        return
                    if db.acquire_lease(orch.con, f"ticket:{key}", me, orch.clock(), ttl=CLAIM_TTL_S):
                        continue  # another worker (or a crashed one whose claim has not expired) has it
                    try:
                        n = orch.advance(key, delay)
                        with lock:
                            total[0] += n
                    except DailyBudgetExceeded:
                        stop.set()
                    finally:
                        db.release_lease(orch.con, f"ticket:{key}", me)
            finally:
                orch.con.close()

        threads = [threading.Thread(target=work, args=(i,), name=f"worker-{i}") for i in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return total[0]

    def advance(self, key: str, delay: float = 0) -> int:
        """Up to MAX_STEPS_PER_TICK steps of one ticket; returns how many moved it. Raises DailyBudgetExceeded."""
        advanced = 0
        for _ in range(MAX_STEPS_PER_TICK):
            self.alive()
            t = self.ticket(key)
            before, error = t.state, t.flags.get("error")
            if retry.must_wait(error, before, self.clock()):
                break  # the last tries failed: wait for the next one, or for a person
            try:
                self.step(key)
            except OverBudget as e:
                self.over_budget(key, e)
            except DailyBudgetExceeded:
                raise
            except HookBlocked:
                break  # recorded by the hook gate; the ticket waits for a person
            except Exception as e:  # recorded; the ticket stays where it was and is retried next tick
                db.event(
                    self.con,
                    key,
                    "handler_error",
                    self.clock(),
                    state=before,
                    error=f"{type(e).__name__}: {e}",
                )
                self.step_failed(key, e)
                break
            if error:  # it worked this time
                retry.clear(self.con, key)
            if self.ticket(key).state == before:
                self.alert_if_waiting(key)
                break
            advanced += 1
            self.alive()
            if delay:
                time.sleep(delay)
        return advanced

    def alert_if_waiting(self, key: str) -> None:
        """Say once per arrival that a ticket waits for a person. Asked only after the gate's own handler ran and left
        the ticket there, so a gate that lets it through (a pre-approved child, a chore, a plan trusted at L2) is
        silent. The arrival is claimed before the alert goes out: a crash can lose one, never repeat one."""
        t = self.ticket(key)
        ask = alerts.ASKS.get(t.state)
        if not self.notify or not ask or t.state in self.held_states() or t.flags.get("hook_block"):
            return  # held by the operator or by a hook: an answer would not move it (a hook sends its own alert)
        arrival = self.con.execute("SELECT MAX(id) FROM transitions WHERE ticket = ?", (key,)).fetchone()[0]
        claimed = self.con.execute(
            "INSERT OR IGNORE INTO posted (idem_key, ticket, comment_id, at) VALUES (?, ?, NULL, ?)",
            (f"{key}:alert:{arrival}", key, self.clock()),
        )
        if not claimed.rowcount:
            return
        if t.state == "awaiting-plan-approval" and t.flags.get("plan_gate") == "veto":
            ask = f"starts building in {self.f.spec.trust.veto_window_h:g}h unless you object to the plan"
        self.notify(f"Factory: {key} {ask}", t.title, kind=alerts.GATE, ticket=key)

    def step_failed(self, key: str, e: Exception) -> None:
        """Record why the ticket did not move and when it is tried again; after too many tries, hold it and say so."""
        t = self.ticket(key)
        error = retry.after(t.flags.get("error"), t.state, e, self.clock())
        self.set_flags(t, error=error)
        if error["held"]:
            db.event(self.con, key, "error_held", self.clock(), state=t.state, tries=error["count"])
            if self.notify:
                self.notify(f"Factory: {key} needs a person", f"{t.title}: {error['message']}", ticket=key)

    def _intake_note(self, kind: str, said: dict[str, str]) -> None:
        """Record why intake left something out: once while the reason stays the same, not on every poll."""
        for what, why in said.items():
            if self._intake_said.get(what) != why:
                db.event(self.con, None, kind, self.clock(), what=what, why=why)
        self._intake_said = dict(said)

    def _lane_flags(self, key: str) -> dict:
        """What a new ticket starts with: where it came from, and the lane it is in (a mission, a chore, an incident, a
        charter). A later lane's flags win."""
        source = db.get_control(self.con, f"source:{key}", "tracker")  # tracker, mcp, console, ci
        flags = {"source": source}
        child = self.con.execute(
            "SELECT parent, child_id FROM mission_children WHERE ticket = ?", (key,)
        ).fetchone()
        if child:  # the mission's approval covers its children's scope: no questions, spec and plan pre-approved
            flags.update(
                mission=child["parent"],
                mission_child=child["child_id"],
                clarify_override="no-questions",
                preapproved=f"/approve-mission on {child['parent']}",
                mission_context=self.mission_context(child["parent"], child["child_id"]),
            )
        rec = self.con.execute("SELECT recipe FROM recipe_runs WHERE ticket = ?", (key,)).fetchone()
        if rec and rec["recipe"] in self.f.recipes:  # the chore lane: no questions, pre-approved, own budget
            flags.update(
                chore=rec["recipe"],
                clarify_override="no-questions",
                preapproved=f"the chore lane (recipe {rec['recipe']})",
                budget_hard=self.f.recipes[rec["recipe"]].budget_usd,
            )
        inc = self.con.execute("SELECT id FROM incidents WHERE hotfix_ticket = ?", (key,)).fetchone()
        if inc:  # the incident lane: no questions, pre-approved scope, smaller budget; the PR review stays
            flags.update(
                incident=inc["id"],
                clarify_override="no-questions",
                preapproved=f"the incident lane (incident #{inc['id']})",
                budget_hard=self.f.spec.release.incident_budget_usd,
            )
        ch = self.con.execute("SELECT charter FROM charter_tickets WHERE ticket = ?", (key,)).fetchone()
        if ch:
            flags.update(charter=ch["charter"])
        return flags

    def intake(self) -> list[str]:
        spec = self.f.spec.tracker
        projects.apply_repos(self.f, self.con)  # repos added from the console
        new = []
        keys = list(dict.fromkeys([*spec.projects, *projects.all_tracker_keys(self.con)]))
        for issue in self.tracker.search_assigned(keys, spec.issue_types):
            now = self.clock()
            known = self.con.execute("SELECT state FROM tickets WHERE key = ?", (issue.key,)).fetchone()
            if known:
                # Once the spec is approved, agents work from that. A later edit of the ticket would reach
                # them without anyone having approved it, so the text they see stays as it was.
                if known["state"] in EDITABLE_STATES:
                    self.con.execute(
                        "UPDATE tickets SET title = ?, description = ? WHERE key = ?",
                        (issue.title, issue.description, issue.key),
                    )
                self.con.execute("UPDATE tickets SET updated_at = ? WHERE key = ?", (now, issue.key))
                continue
            project = projects.project_for_key(self.con, issue.key)  # by the key's prefix; None: admins only
            repo = projects.primary_repo(self.con, project, self.f.spec.repos)
            latest = getattr(self.tracker, "latest_comment_id", None)
            read_from = latest(issue.key) if latest else None  # GitHub: the talk before the label is not a reply
            wanted = db.get_control(self.con, f"repo:{issue.key}")  # a mission child: the repo the Lead named
            if wanted:
                repo = projects.child_repo(self.con, project, wanted, self.f.spec.repos)
            self.con.execute(
                "INSERT INTO tickets (key, repo, title, description, creator, issue_type, state, state_since,"
                " created_at, updated_at, last_comment_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    issue.key,
                    repo,
                    issue.title,
                    issue.description,
                    issue.reporter,
                    issue.issue_type,
                    self.bp.start,
                    now,
                    now,
                    now,
                    read_from,
                ),
            )
            projects.assign_ticket(self.con, issue.key, project, repo)
            self.con.execute(
                "INSERT INTO transitions (ticket, from_state, to_state, why, at) VALUES (?, ?, ?, ?, ?)",
                (issue.key, None, self.bp.start, "assigned to the bot", now),
            )
            flags = self._lane_flags(issue.key)
            self.con.execute("UPDATE tickets SET flags_json = ? WHERE key = ?", (json.dumps(flags), issue.key))
            db.event(self.con, issue.key, "intake", now, title=issue.title)
            new.append(issue.key)
        self._intake_note("intake_skipped", getattr(self.tracker, "skipped", {}))
        return new

    def step(self, key: str) -> None:
        t = self.ticket(key)
        self.handle_commands(t)
        t = self.ticket(key)
        handler = self.bp.states[t.state].handler
        if t.state == "blocked":
            return self.unblock(t)
        if t.state in self.held_states():
            return None  # the operator holds the line at this state (`factory hold <state>`)
        block = t.flags.get("hook_block")
        if block:
            if block["from"] != t.state:  # a person moved the ticket (handoff, escalation): the block is moot
                self.set_flags(t, hook_block=None, hook_retry=None)
                t = self.ticket(key)
            elif not t.flags.get("hook_retry"):
                return None  # waiting for a person to fix the cause and retry (`factory hooks retry`, /tpm-note)
            else:
                # Retry only the blocked move (its hooks run again), never the handler: the Dev is not re-billed.
                self.set_flags(t, hook_retry=None)
                self.transition(self.ticket(key), block["to"], block.get("when"), why=block.get("why", ""))
                return None
        if handler is None:
            if not t.flags.get(f"held:{t.state}"):
                self.set_flags(t, **{f"held:{t.state}": True})
                db.event(self.con, key, "state_not_built", self.clock(), state=t.state)
            return None
        return getattr(self, f"h_{handler}")(t)

    # ------------------------------------------------------------------ helpers

    def held_states(self) -> set[str]:
        return {x for x in db.get_control(self.con, "hold").split(",") if x}

    def ticket(self, key: str) -> Ticket:
        return Ticket(self.con.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone())

    def set_flags(self, t: Ticket, **changes) -> None:
        """Change these flags and no others. Always from the flags as stored now: `t` may have been read before another
        helper wrote some (the pinned profile, `installed`), and writing its copy back would silently undo them."""
        flags = self.ticket(t.key).flags
        for k, v in changes.items():
            if v is None:
                flags.pop(k, None)
            else:
                flags[k] = v
        self.con.execute(
            "UPDATE tickets SET flags_json = ?, updated_at = ? WHERE key = ?", (json.dumps(flags), self.clock(), t.key)
        )

    def transition(self, t: Ticket, to: str, when: str | None = None, why: str = "") -> None:
        src = t.state
        target = self.bp.states.get(to)
        declared = any(x.from_ == src and x.to == to and x.when == when for x in self.bp.transitions)
        global_ok = target is not None and target.global_ and not self.bp.states[src].terminal
        if not (declared or global_ok):
            db.event(self.con, t.key, "illegal_transition", self.clock(), src=src, dst=to, when=when)
            raise IllegalTransition(f"{t.key}: {src} -> {to} ({when}) is not declared in the blueprint")
        if not target.global_:  # moves into a global state are safety exits: hooks never block them
            self.hook_gate(t, src, to, when, why)
        now = self.clock()
        extra = {}
        if t.flags.get("hook_block"):
            extra["hook_block"] = None
        if target is not None and target.global_:
            extra["blocked_from"] = src
        own_tx = not self.con.in_transaction  # the state, its flags and its audit row land together or not at all
        if own_tx:
            self.con.execute("BEGIN IMMEDIATE")
        try:
            self.con.execute(
                "UPDATE tickets SET state = ?, state_since = ?, reminded_at = NULL, updated_at = ? WHERE key = ?",
                (to, now, now, t.key),
            )
            if extra:
                self.set_flags(self.ticket(t.key), **extra)
            self.con.execute(
                "INSERT INTO transitions (ticket, from_state, to_state, why, at) VALUES (?, ?, ?, ?, ?)",
                (t.key, src, to, why or (when or ""), now),
            )
            if own_tx:
                self.con.execute("COMMIT")
        except BaseException:
            if own_tx:
                self.con.execute("ROLLBACK")
            raise
        if own_tx and src in RECORDED_AFTER:
            records.keep(self, t.key)
        status = STATUS_FOR_STATE.get(to)
        if status:
            try:
                self.tracker.set_status(t.key, status)
            except Exception as e:  # a missing tracker status must not stop the line
                db.event(self.con, t.key, "status_failed", now, status=status, error=str(e))
        if to in ("blocked", "escalated", "over-budget") and self.notify:
            reason = why.removeprefix(f"{t.key}: ")  # for over-budget: what it has spent, and the limit
            self.notify(f"Factory: {t.key} {to}", f"{t.title} · {reason}" if reason else t.title, ticket=t.key)

    # ------------------------------------------------------------------ hooks (Phase 8, R6.7)

    def worktree_if_any(self, t: Ticket) -> Path | None:
        path = self.workspace.worktree(t.key)
        return path if (path / ".git").exists() else None

    def hook_context(self, t: Ticket, changed: list[str]) -> dict:
        flags = t.flags
        plan = json.loads(t.plan_json) if t.plan_json else {}
        return {
            "ticket": {
                "key": t.key,
                "title": t.title,
                "repo": t.repo,
                "state": t.state,
                "creator": t.creator,
                "work_type": t.work_type,
                "size": t.size,
            },
            "tpm_note": flags.get("tpm_note", ""),
            "plan": {k: plan.get(k) for k in ("size", "touches_schema", "touches_sensitive")} if plan else {},
            "changed_files": changed,
        }

    def hook_gate(self, t: Ticket, src: str, to: str, when: str | None, why: str) -> None:
        """Run the transition hooks for src -> to. A failing blocking hook raises HookBlocked and keeps the move."""
        candidates = list(H.for_transition(self.f, t.repo, src, to, when, None))
        if not candidates:
            return
        tree = self.worktree_if_any(t)
        changed = Workspace.changed_files(tree) if tree and any(h.paths for _, h in candidates) else []
        matched = list(H.for_transition(self.f, t.repo, src, to, when, changed))
        if not matched:
            return
        ctx = {**self.hook_context(t, changed), "event": "transition", "from": src, "to": to, "when": when}
        env = {
            "FACTORY_TICKET": t.key,
            "FACTORY_EVENT": "transition",
            "FACTORY_FROM": src,
            "FACTORY_TO": to,
            "FACTORY_WHEN": when or "",
        }
        detail = {"from": src, "to": to, "when": when}
        out = H.HookOutcome()
        for scope, h in matched:
            r = H.run_hook(self.f, scope, h, ctx, tree, env)
            H.record(self.con, t.key, "transition", detail, r, self.clock())
            out.results.append(r)
        if not out.blocked:
            return
        now = self.clock()
        names = [r.hook for r in out.blocked]
        self.set_flags(
            t,
            hook_block={
                "from": src,
                "to": to,
                "when": when,
                "why": why,
                "hooks": names,
                "reason": out.reason(),
                "at": now,
            },
            hook_retry=None,
        )
        db.event(self.con, t.key, "hook_blocked", now, src=src, dst=to, when=when, hooks=names, reason=out.reason())
        n = self.con.execute("SELECT COUNT(*) FROM events WHERE ticket = ? AND kind = 'hook_blocked'", (t.key,))
        self.post(
            t,
            f"hook-blocked:{n.fetchone()[0]}",
            f"Held at {src}: the {', '.join(names)} check blocked the move to {to}. {out.reason()}",
            mention=False,
        )
        if self.notify:
            self.notify(f"Factory: {t.key} held by a hook", out.reason(), ticket=t.key)
        raise HookBlocked(f"{t.key}: {src} -> {to} blocked by {', '.join(names)}: {out.reason()}")

    def retry_hooks(self, key: str, by: str = "operator") -> str:
        r = H.request_retry(self.con, key, by, self.clock())
        return f"retry queued: {r['retry']} runs its hooks again on the next tick" if r["ok"] else r["error"]

    def edit_hooks(self, t: Ticket, path: Path, edits, who: str) -> None:
        """Tool-call hooks: every agent write is an edit the orchestrator applies. A blocking failure rejects the
        whole change (raised as WorkspaceError, so it goes back to the agent as failing evidence)."""
        from .workspace import WorkspaceError

        for e in edits:
            matched = list(H.for_tool(self.f, t.repo, "edit", e.path))
            if not matched:
                continue
            ctx = {
                **self.hook_context(t, []),
                "event": "tool",
                "tool": "edit",
                "agent": who,
                "edit": {
                    "path": e.path,
                    "action": e.action,
                    "content": e.content or "",  # whole: the context is a file, and a key may sit late in it
                    "find": (e.find or "")[:4000],
                },
            }
            env = {"FACTORY_TICKET": t.key, "FACTORY_EVENT": "tool", "FACTORY_TOOL": "edit", "FACTORY_PATH": e.path}
            detail = {"tool": "edit", "path": e.path, "action": e.action, "agent": who}
            for scope, h in matched:
                r = H.run_hook(self.f, scope, h, ctx, path, env)
                H.record(self.con, t.key, "tool", detail, r, self.clock())
                if r.blocks:
                    last = r.output.strip().splitlines()[-1] if r.output.strip() else "failed"
                    db.event(
                        self.con,
                        t.key,
                        "hook_blocked",
                        self.clock(),
                        tool="edit",
                        path=e.path,
                        hooks=[r.hook],
                        reason=last,
                    )
                    raise WorkspaceError(f"the {r.hook} hook rejected the edit to {e.path}: {last}")

    def comments_since(self, t: Ticket) -> list:
        """The ticket's comments after the last one handled, fetched once per tick (PERF-1): handle_commands and
        replies both read them on every step, which was one tracker request per step per ticket."""
        cache = self.__dict__.setdefault("_comments", {})
        k = (t.key, t.last_comment_id)
        if k not in cache:
            cache[k] = self.tracker.comments(t.key, after_id=t.last_comment_id)
        return cache[k]

    def approval_ok(self, t: Ticket, c, command: str) -> bool:
        """Only the ticket's creator or a listed approver may approve (SEC-3). Where the tracker knows who can write to
        the repo (GitHub Issues), that decides instead: the creator of an issue on a public repo can be a stranger.
        Anyone else's approval is recorded, answered once, and otherwise ignored."""
        listed = c.author == t.creator or c.author in self.f.spec.repos[t.repo].approvers
        if listed if c.writer is None else c.writer:
            return True
        who = (
            "only the ticket's creator or a listed approver"
            if c.writer is None
            else "only someone who can write to the repo"
        )
        db.event(self.con, t.key, "approval_refused", self.clock(), command=command, author=c.author)
        self.post(
            t,
            f"refused:{command}:{c.id}",
            f"/{command} from {c.author} was not applied: {who} can approve.",
            mention=False,
        )
        return False

    def post(self, t: Ticket, idem: str, body: str, mention: bool = True) -> None:
        key = f"{t.key}:{idem}"
        if self.con.execute("SELECT 1 FROM posted WHERE idem_key = ?", (key,)).fetchone():
            return
        c = self.tracker.add_comment(t.key, body, mention=t.creator if mention else None)
        self.con.execute(
            "INSERT INTO posted (idem_key, ticket, comment_id, at) VALUES (?, ?, ?, ?)",
            (key, t.key, c.id, self.clock()),
        )
        db.event(self.con, t.key, "comment_posted", self.clock(), idem=idem, chars=len(body))

    def replies(self, t: Ticket, consume: bool = True) -> list[Comment]:
        """New comments by people (not the factory's own posts) since the last one handled."""
        ours = {r["comment_id"] for r in self.con.execute("SELECT comment_id FROM posted WHERE ticket = ?", (t.key,))}
        new = self.comments_since(t)
        people = [c for c in new if c.id not in ours and not c.own]
        if consume and new:
            self.con.execute("UPDATE tickets SET last_comment_id = ? WHERE key = ?", (new[-1].id, t.key))
            if people:
                db.event(self.con, t.key, "human_comment", self.clock(), n=len(people))
        return people

    def wait_timers(self, t: Ticket) -> None:
        elapsed_h = (self.clock() - t.state_since) / 3600
        if elapsed_h >= self.pol.clarify.block_after_h:
            self.post(
                t,
                f"blocked:{t.state}:{int(t.state_since)}",
                f"Marked blocked: no reply in {self.pol.clarify.block_after_h:g}h. Reply here to continue.",
            )
            self.transition(t, "blocked", why=f"no reply in {self.pol.clarify.block_after_h:g}h")
        elif elapsed_h >= self.pol.clarify.remind_after_h and not t.reminded_at:
            self.post(t, f"remind:{t.state}:{int(t.state_since)}", brevity.reminder_comment(t.state))
            self.con.execute("UPDATE tickets SET reminded_at = ? WHERE key = ?", (self.clock(), t.key))

    def handle_commands(self, t: Ticket) -> None:
        """/trust, /ask-me and /no-questions work in any state; /approve and /approve-plan are read by their state.
        On a public repo the creator can be a stranger: they may answer questions on their own ticket, but not approve
        it or loosen the checks on it (/trust, /tpm-note)."""
        rows = self.comments_since(t)
        for c in rows:
            cmd = brevity.command(c.body)
            idem = f"{t.key}:cmd:{c.id}"
            if not cmd or c.own or self.con.execute("SELECT 1 FROM posted WHERE idem_key = ?", (idem,)).fetchone():
                continue
            if cmd.startswith("trust ") and c.author == t.creator and c.writer is not False:
                refusal = trust.override(
                    self.con, t.creator, t.repo, cmd.split()[1], self.clock(), self.f.spec.trust, by=c.author
                )
                db.event(self.con, t.key, "trust_override", self.clock(), level=cmd.split()[1], refused=refusal)
            elif cmd in ("ask-me", "no-questions"):
                self.set_flags(t, clarify_override=cmd)
                t = self.ticket(t.key)
            elif cmd == "tpm-note" and c.author != self.f.spec.tracker.bot and c.writer is not False:
                m = re.search(r"^\s*/tpm-note\s+(.+)$", c.body, re.I | re.M)
                if not m:
                    continue
                self.set_flags(
                    t,
                    tpm_note=m.group(1).strip(),
                    tpm_note_by=c.author,
                    hook_retry=True if t.flags.get("hook_block") else None,
                )
                db.event(self.con, t.key, "tpm_note", self.clock(), by=c.author, chars=len(m.group(1)))
                t = self.ticket(t.key)
            else:
                continue
            self.con.execute(
                "INSERT INTO posted (idem_key, ticket, comment_id, at) VALUES (?, ?, NULL, ?)",
                (idem, t.key, self.clock()),
            )

    def over_budget(self, key: str, e: OverBudget) -> None:
        t = self.ticket(key)
        if t.state == "over-budget":
            return
        self.post(
            t,
            f"over-budget:{int(self.clock())}",
            f"Stopped: this ticket reached its ${e.hard:g} budget (spent ${e.spent:.2f}). An operator can"
            " raise it and resume.",
            mention=False,
        )
        self.transition(t, "over-budget", why=str(e))

    def agent(self, t: Ticket, role: str, stage: str, inputs: dict):
        notes = self.con.execute(
            "SELECT id, note, by FROM steer_notes WHERE ticket = ? AND read_at IS NULL ORDER BY id", (t.key,)
        ).fetchall()
        if notes:  # live steering: an operator's note reaches the agent's next turn (never the tracker)
            inputs = {**inputs, "operator_notes": [f"{n['by']}: {n['note']}" for n in notes]}
        inputs = self.with_knowledge(t, role, stage, inputs)
        inputs = extras.context(self, t, role, stage, inputs)
        comments = A.unread(self.con, t.key, role, stage)
        if comments:  # comments on this agent's artifacts (R6.5), typed and anchored to a line
            inputs = {**inputs, "artifact_comments": comments}
        shown = design.pictures(self, t, role, stage)
        out, _ = run_agent(self.ctx, ticket=t.key, role=role, stage=stage, inputs=inputs, pictures=shown)
        if comments:
            A.mark_read(self.con, [c["id"] for c in comments], f"{role}/{stage}", self.clock())
            db.event(
                self.con, t.key, "artifact_comments_read", self.clock(), agent=role, stage=stage, comments=len(comments)
            )
        for n in notes:
            self.con.execute(
                "UPDATE steer_notes SET read_at = ?, read_by = ? WHERE id = ?",
                (self.clock(), f"{role}/{stage}", n["id"]),
            )
        if notes:
            db.event(self.con, t.key, "steer_read", self.clock(), agent=role, stage=stage, notes=len(notes))
        return out

    def with_knowledge(self, t: Ticket, role: str, stage: str, inputs: dict) -> dict:
        """RAG: the passages closest to this ticket among its own project's documents and the shared ones, as a
        `knowledge` input for the agents that read requirements. The ticket itself stays the source of truth: knowledge
        is background, cited by name. A search that fails is recorded and the agent goes without."""
        spec = self.f.spec.rag
        if not spec.enabled or role not in spec.agents or "ticket" not in inputs:
            return inputs
        try:
            part = self.knowledge
            if part is None:
                return inputs
            tk = inputs["ticket"]
            answers = " ".join(str(a) for a in inputs.get("answers", []))
            text = f"{tk.get('title', '')}\n{tk.get('description', '')}\n{answers}"
            # The ticket's own project; its repo may be in several.
            out = part.passages(Subject(projects.ticket_project(self.con, t.key), t.repo, text))
        except Exception as e:  # noqa: BLE001 - background only (the local model may be missing on this machine)
            error = f"{type(e).__name__}: {e}"[:500]
            db.event(self.con, t.key, "knowledge_error", self.clock(), agent=role, stage=stage, error=error)
            return inputs
        if not out:
            return inputs
        db.event(
            self.con, t.key, "knowledge_used", self.clock(), agent=role, stage=stage,
            sources=sorted({h["source"] for h in out}), chunks=len(out),
        )  # fmt: skip
        return {**inputs, "knowledge": out}

    # ------------------------------------------------------------------ operator steering (Phase 5)

    def steer(self, key: str, note: str, by: str = "operator") -> int:
        self.ticket(key).row  # noqa: B018  (raises on an unknown ticket)
        cur = self.con.execute(
            "INSERT INTO steer_notes (ticket, note, by, at) VALUES (?, ?, ?, ?)", (key, note.strip(), by, self.clock())
        )
        db.event(self.con, key, "steer", self.clock(), by=by, chars=len(note))
        return cur.lastrowid

    def handoff(self, key: str, by: str = "operator") -> Path:
        """Hand the ticket to a person in its worktree: write the handoff files, park it in `handed-off`. Only once
        there is a plan (there is nothing to build before it), and under the tick lease so the runner isn't mid-step
        on this ticket."""
        t = self.ticket(key)
        if not t.plan_json or t.state in HUMAN_WAIT_STATES or self.bp.states[t.state].terminal:
            raise ValueError(f"{key} is at {t.state}: hand off once it has an approved plan and is building")
        with self.lease(wait_s=60) as holder:
            if holder:
                raise ValueError(f"the runner ({holder}) is working on the line; try again in a moment")
            return self._handoff(self.ticket(key), by)

    def _handoff(self, t: Ticket, by: str) -> Path:
        key = t.key
        path, _ = self.ensure_workspace(t)
        self.runner.release(t.key)
        d = path / HANDOFF_DIR
        d.mkdir(exist_ok=True)
        Workspace.exclude(path, [HANDOFF_DIR + "/"])
        spec = json.loads(t.spec_json) if t.spec_json else {}
        plan = json.loads(t.plan_json) if t.plan_json else {}
        ev = t.flags.get("evidence") or []
        lines = [
            f"# Handoff: {t.key} {t.title}",
            "",
            f"Handed off by {by} from state `{t.state}`. The factory is waiting; nothing runs on this ticket until you"
            " resume it.",
            "",
            "## Spec",
            "",
            *([f"- {x}" for x in brevity.render_spec(Spec.model_validate(spec))] if spec else ["(no spec yet)"]),
            "",
            "## Plan",
            "",
            *[f"- [{s['owner']}] {s['title']} {', '.join(s.get('files', []))}" for s in plan.get("subtasks", [])],
            "",
            "## Last failing evidence",
            "",
            *([f"- {e['check']}: {e['output_tail'][-400:]}" for e in ev] or ["- none"]),
            "",
            "## To resume",
            "",
            f"1. Make your changes here (branch `{branch_for(t.key)}`); write anything the agents should know in"
            f" `{HANDOFF_DIR}/NOTES.md`.",
            f"2. Run `factory resume {t.key} --handoff`. Your changes go to verify as the Dev's change; your notes"
            " reach the next agent as operator notes.",
        ]
        (d / "HANDOFF.md").write_text("\n".join(lines) + "\n")
        if not (d / "NOTES.md").exists():
            (d / "NOTES.md").write_text("")
        (d / "handoff.json").write_text(json.dumps({"ticket": t.key, "from": t.state, "by": by, "at": self.clock()}))
        head = Workspace.shas(path, self.repo_spec(t).default_branch)["head_sha"]
        self.set_flags(t, handoff={"from": t.state, "by": by, "at": self.clock(), "path": str(path), "head": head})
        self.transition(self.ticket(key), "handed-off", why=f"handed off to {by}")
        return path

    def resume_handoff(self, key: str) -> str:
        """Back from a person: their notes become operator notes; their changes go to verify as the change."""
        with self.lease(wait_s=60) as holder:
            if holder:
                raise ValueError(f"the runner ({holder}) is working on the line; try again in a moment")
            return self._resume_handoff(key)

    def _resume_handoff(self, key: str) -> str:
        t = self.ticket(key)
        if t.state != "handed-off":
            raise ValueError(f"{key} is {t.state}, not handed-off")
        path = self.workspace.worktree(key)
        notes_file = path / HANDOFF_DIR / "NOTES.md"
        notes = notes_file.read_text().strip() if notes_file.exists() else ""
        if notes:
            self.steer(key, notes, by="handoff")
        changed = Workspace.changed_files(path) if path.exists() else []
        if self.building is None and path.exists():  # how every change is made here, so the rules for edits hold
            blocked = execution_part.look_over(self, t, path, changed)
            if blocked:
                why = f"the plan does not allow {', '.join(blocked)}"
                self.set_flags(t, human_edited=True)
                self.transition(self.ticket(key), "implement", "handed_back_no_change", why=why)
                return self.ticket(key).state  # implement takes it to the plan, for a person to approve
        self.set_flags(t, human_edited=bool(changed) or t.flags.get("human_edited", False), evidence=None)
        if changed:
            self.set_flags(self.ticket(key), changed=sorted(set(t.flags.get("changed", [])) | set(changed)))
        with contextlib.suppress(HookBlocked):  # e.g. the person's change adds a migration with no TPM note
            if changed:
                why = f"{len(changed)} files changed by a person"
                self.transition(self.ticket(key), "verify", "handed_back", why=why)
            else:
                self.transition(
                    self.ticket(key), "implement", "handed_back_no_change", why="no changes: back to the Dev"
                )
        return self.ticket(key).state

    def lessons_for(self, t: Ticket, agent: str, extra: str = "", kinds: tuple[str, ...] | None = None) -> list[dict]:
        """Top-k lessons for this creator and repo (at most lessons.max_tokens), recorded as served to the ticket."""
        return self.lessons.retrieve(
            f"{t.title} {t.description} {t.work_type or ''} {extra}",
            ticket=t.key,
            agent=agent,
            now=self.clock(),
            creator=t.creator,
            repo=t.repo,
            kinds=kinds,
        )

    def assumption_for(self, t: Ticket, q) -> dict:
        """A question turned into a stated assumption, with the evidence it came from (R5.2): a lesson holding this
        creator's earlier answer, a past ticket where they answered the same question, or the sealed prediction."""
        lesson = self.lessons.answer_for(q.text, t.creator, t.repo)
        if lesson:
            self.lessons.mark_used(lesson["id"], t.key, "pm", self.clock())
            return {"question": q.text, "predicted": lesson["answer"], "source": f"lesson L{lesson['id']}"}
        past = self.con.execute(
            "SELECT p.actual, p.ticket FROM predictions p JOIN tickets k ON k.key = p.ticket WHERE k.creator = ?"
            " AND k.repo = ? AND p.actual IS NOT NULL AND p.question = ? AND p.ticket != ? ORDER BY p.id DESC LIMIT 1",
            (t.creator, t.repo, q.text, t.key),
        ).fetchone()
        if past:
            return {"question": q.text, "predicted": past["actual"], "source": past["ticket"]}
        return {"question": q.text, "predicted": q.predicted, "source": f"prediction, confidence {q.confidence:.2f}"}

    def score_safely(self, t: Ticket, only: list[str] | None = None) -> list[dict]:
        """Run the scorers; a scorer problem is recorded and never stops the line."""
        try:
            return scoring.score_ticket(self.ctx, self.tracker, t.key, only)
        except Exception as e:
            db.event(self.con, t.key, "score_error", self.clock(), error=f"{type(e).__name__}: {e}")
            return []

    def retro(self, t: Ticket, reverted: str | None = None) -> dict:
        """The Lead's retro: candidate lessons go in as pending; served lessons that helped are credited."""
        fl = t.flags
        used = self.lessons.used_on(t.key)
        success = (
            not reverted and fl.get("rework", 0) == 0 and fl.get("review_rounds", 0) == 0 and bool(fl.get("merged_at"))
        )
        out: Retro = self.agent(
            t,
            "lead",
            "retro",
            {
                "ticket": self.ticket_input(t),
                "answers": fl.get("answers", []),
                "review_comments": fl.get("review_comments", []),
                "failed_checks": fl.get("failed_checks", []),
                "assumptions_corrected": fl.get("assumptions_corrected", []),
                "lessons_used": used,
                "success": success,
                "reverted": reverted,
            },
        )
        added = []
        for lesson in out.lessons:
            lid, created = self.lessons.add(
                lesson.text,
                lesson.kind,
                self.clock(),
                creator=t.creator if lesson.scope == "creator" else None,
                repo=t.repo if lesson.scope in ("creator", "repo") else None,
                work_type=t.work_type,
                question=lesson.question,
                answer=lesson.answer,
                source_ticket=t.key,
                why=f"retro of {t.key}",
            )
            if created:
                added.append(lid)
        settled = self.lessons.settle(t.key, set(out.helped) & set(used), self.clock())
        db.event(self.con, t.key, "retro", self.clock(), added=added, **settled)
        return {"added": added, **settled}

    def asks(self, t: Ticket):
        """The agents, for a part's work on this ticket: with its steering notes, knowledge and budget."""
        return lambda role, stage, inputs: self.agent(t, role, stage, inputs)

    def planned(self, t: Ticket, steps: bool = True):
        """The spec as it was approved, and the plan so far, as a record."""
        plan = json.loads(t.plan_json) if steps else {"size": t.size}
        return plan_from(t.key, t.repo, t.title, json.loads(t.spec_json), plan)

    def ticket_input(self, t: Ticket) -> dict:
        out = {
            "key": t.key,
            "title": t.title,
            "description": t.description,
            "type": t.issue_type,
            "repo": t.repo,
            "creator": t.creator,
        }
        if t.flags.get("mission_context"):  # background only: a child is sized and specified on its own
            out["mission"] = t.flags["mission_context"]
        return out

    # ------------------------------------------------------------------ handlers (one per blueprint state)

    def h_intake(self, t: Ticket) -> None:
        self.transition(t, "clarify", why="new ticket")

    def h_clarify(self, t: Ticket) -> None:
        round_no = t.round + 1
        flags = t.flags
        unanswered = flags.get("unanswered", [])
        planner = planning_part.for_ticket(self, t)
        if planner is None:
            return planning_part.needed(self, t)
        if flags.get("given_plan"):
            return self.transition(t, "spec", "skip_allowed", why=f"plan given by {flags.get('given_by', 'a person')}")
        lessons = self.lessons_for(t, "pm", kinds=("clarify", "spec")) if round_no == 1 else []
        repos_here = []
        if round_no == 1 and not flags.get("mission"):  # only a project with several repos is asked about them
            repos_here = projects.project_repo_names(self.con, projects.ticket_project(self.con, t.key))
        several = repos_here if len(repos_here) > 1 else []
        found = planner.clarify(self.asks(t), Request(self.ticket_input(t), lessons), round_no, unanswered, several)
        questions, tpm = list(found.questions), found.about
        if round_no == 1 and tpm is not None:
            self.con.execute(
                "UPDATE tickets SET work_type = ?, size = ? WHERE key = ?", (tpm.work_type, tpm.size, t.key)
            )
            self.set_flags(t, sensitive=tpm.sensitive, modules=tpm.modules)
            if tpm.migration_note.strip() and not t.flags.get("tpm_note"):
                self.set_flags(t, tpm_note=tpm.migration_note.strip(), tpm_note_by="tpm")
            t = self.ticket(t.key)
            if tpm.oversized and t.flags.get("mission"):  # a mission child must itself be one reviewable change
                self.post(
                    t,
                    "rejected",
                    f"This ticket is too large to build as one change ({tpm.size}): "
                    f"{tpm.reason or 'please split it into smaller tickets'}.",
                )
                return self.transition(t, "rejected", "oversized", why=tpm.reason)
            if tpm.oversized or (tpm.spans_repos and several):
                # R6.2: no longer a rejection; the Lead proposes a mission. A change across several repos is one too:
                # each child changes one repo, with its own PR, and the parent is done when every child has landed.
                why = tpm.reason or (f"spans {len(repos_here)} repos" if tpm.spans_repos else tpm.size)
                return self.transition(t, "mission-plan", "oversized_mission", why=why)
            questions += found.technical
            if flags.get("clarify_override") != "no-questions":
                # Learned clarification (R5.2): the creator x repo x work type profile decides how much to ask.
                d = clarify.decide(
                    self.con,
                    creator=t.creator,
                    repo=t.repo,
                    work_type=tpm.work_type,
                    sensitive=tpm.sensitive,
                    modules=tpm.modules,
                    questions=questions,
                    override=flags.get("clarify_override"),
                    spec=self.f.spec.clarification,
                    now=self.clock(),
                )
                ask, assume = clarify.split_for_level(d, questions, self.f.spec.clarification)
                assumed = [self.assumption_for(t, q) for q in assume]
                self.set_flags(
                    t,
                    clarify_level=d.level,
                    clarify_profile_level=d.profile_level,
                    clarify_reason=d.reason,
                    clarify_triggers=d.triggers,
                    unanswered_assumed=assumed or None,
                )
                db.event(
                    self.con,
                    t.key,
                    "clarify_level",
                    self.clock(),
                    level=d.level,
                    profile=d.profile_level,
                    reason=d.reason,
                    triggers=d.triggers,
                    asked=len(ask),
                    assumed=len(assumed),
                )
                t = self.ticket(t.key)
                flags = t.flags
                if d.level == "C2":
                    return self.transition(t, "spec", "skip_allowed", why=f"C2: {d.reason}")
                questions = ask
        if flags.get("clarify_override") == "no-questions":
            questions = []

        kept = []
        for q in questions[: self.pol.clarify.max_questions]:
            if brevity.leaks_prediction(q.text, q.predicted):
                db.event(self.con, t.key, "prediction_leak_dropped", self.clock(), question=q.text)
                continue
            kept.append(q)
        if not kept:
            if flags.get("clarify_override") == "no-questions":
                # /no-questions: every open point becomes a stated assumption in the spec (R5.3 override).
                assumed = [
                    {"question": u.get("text") or u.get("question"), "predicted": u["predicted"]} for u in unanswered
                ] + [{"question": q.text, "predicted": q.predicted} for q in found.questions]
                self.set_flags(t, unanswered_assumed=assumed, unanswered=None)
                self.con.execute("UPDATE tickets SET round = ? WHERE key = ?", (round_no, t.key))
                return self._skip_to_spec(t)
            # Level C0 always asks (C1/C2 arrive in Phase 3): post one open question rather than skipping.
            kept = Questions.model_validate(
                {
                    "questions": [
                        {
                            "text": "Is there anything about this ticket the team should know before building it?",
                            "predicted": "no",
                            "confidence": 0.5,
                        }
                    ]
                }
            ).questions

        self._seal_and_post(t, round_no, kept)

    def _seal_and_post(self, t: Ticket, round_no: int, kept: list) -> None:
        # Seal every prediction BEFORE anything is posted (R5.1): stored with a timestamp and a hash.
        sealed = []
        now = self.clock()
        for i, q in enumerate(kept, 1):
            payload = json.dumps(
                {
                    "ticket": t.key,
                    "round": round_no,
                    "qno": i,
                    "question": q.text,
                    "predicted": q.predicted,
                    "confidence": q.confidence,
                    "sealed_at": now,
                },
                sort_keys=True,
            )
            h = hashlib.sha256(payload.encode()).hexdigest()
            self.con.execute(
                "INSERT OR IGNORE INTO predictions (ticket, round, qno, agent, question, predicted, confidence,"
                " sealed_hash, sealed_at, leading) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (t.key, round_no, i, "pm", q.text, q.predicted, q.confidence, h, now, int(brevity.is_leading(q.text))),
            )
            sealed.append({"qno": i, "sealed_hash": h, "sealed_at": now})
        rec = self.f.path(self.f.spec.paths.runs) / t.key / "clarify"
        rec.mkdir(parents=True, exist_ok=True)
        (rec / f"round-{round_no}.sealed.json").write_text(json.dumps(sealed, indent=2))

        # The comment is built from the question text (and shuffled options) only: no prediction can reach it.
        body = brevity.questions_comment(
            [(q.text, brevity.shuffled(q.options, f"{t.key}:{round_no}:{i}")) for i, q in enumerate(kept, 1)], round_no
        )
        self.post(t, f"questions:{round_no}", body)
        self.con.execute(
            "UPDATE predictions SET posted_at = ? WHERE ticket = ? AND round = ?", (self.clock(), t.key, round_no)
        )
        self.con.execute("UPDATE tickets SET round = ? WHERE key = ?", (round_no, t.key))
        self.set_flags(self.ticket(t.key), unanswered=None)
        self.transition(
            self.ticket(t.key),
            "awaiting-creator",
            "questions_posted",
            why=f"{len(kept)} question{'s' if len(kept) != 1 else ''}",
        )

    def _skip_to_spec(self, t: Ticket) -> None:
        # /no-questions for this ticket: the declared clarify -> spec skip, with every open point as an assumption.
        self.transition(self.ticket(t.key), "spec", "skip_allowed", why="/no-questions")

    def h_awaiting_creator(self, t: Ticket) -> None:
        replies = self.replies(t)
        text = "\n".join(brevity.strip_commands(c.body) for c in replies).strip()
        if not text.strip():
            if t.flags.get("clarify_override") == "no-questions":
                open_qs = self.open_questions(t)
                self.set_flags(t, unanswered_assumed=open_qs, unanswered=None)
                return self.transition(self.ticket(t.key), "spec", "answered", why="/no-questions")
            return self.wait_timers(t)
        qs = self.con.execute(
            "SELECT * FROM predictions WHERE ticket = ? AND round = ? ORDER BY qno", (t.key, t.round)
        ).fetchall()
        answers = brevity.parse_numbered(text, len(qs))
        if not answers and len(qs) > 1:
            answers = {q["qno"]: text.strip() for q in qs}  # an unnumbered reply answers them all in free text
        log = t.flags.get("answers", [])
        unanswered = []
        for q in qs:
            a = answers.get(q["qno"])
            if a:
                self.con.execute(
                    "UPDATE predictions SET actual = ?, matched = ? WHERE id = ?",
                    (a, int(brevity.answer_matches(q["predicted"], a)), q["id"]),
                )
                log.append({"question": q["question"], "answer": a})
            else:
                unanswered.append({"text": q["question"], "predicted": q["predicted"], "confidence": q["confidence"]})
        self.set_flags(t, answers=log)
        t = self.ticket(t.key)
        if unanswered and t.round >= self.pol.clarify.max_rounds:
            self.post(
                t, f"escalated:{t.round}", f"Escalated to a person after {t.round} rounds of questions.", mention=False
            )
            return self.transition(t, "escalated", why=f"{t.round} Q&A rounds, {len(unanswered)} still open")
        if unanswered:
            self.set_flags(t, unanswered=unanswered)
            return self.transition(
                self.ticket(t.key), "clarify", "answered_need_more", why=f"{len(unanswered)} unanswered"
            )
        self.transition(t, "spec", "answered", why="all questions answered")

    def open_questions(self, t: Ticket) -> list[dict]:
        rows = self.con.execute("SELECT * FROM predictions WHERE ticket = ? AND actual IS NULL", (t.key,))
        return [{"question": r["question"], "predicted": r["predicted"]} for r in rows]

    def h_spec(self, t: Ticket) -> None:
        flags = t.flags
        feedback = flags.get("spec_feedback") or ""
        planner = planning_part.for_ticket(self, t, feedback)
        if planner is None:
            return planning_part.needed(self, t, feedback)
        proposed = planner.spec(
            self.asks(t),
            Request(self.ticket_input(t), self.lessons_for(t, "pm", kinds=("clarify", "spec"))),
            flags.get("answers", []),
            flags.get("unanswered_assumed", []),
            feedback,
            self.planned(t, steps=False) if feedback and t.spec_json else None,
        )
        spec, trimmed = brevity.fit_spec(spec_of(proposed))
        if trimmed:
            db.event(self.con, t.key, "brevity_trimmed", self.clock(), what="spec")
        version = flags.get("spec_version", 0) + 1
        self.con.execute("UPDATE tickets SET spec_json = ? WHERE key = ?", (spec.model_dump_json(), t.key))
        posted = list(dict.fromkeys(flags.get("assumptions_posted", []) + list(spec.assumptions)))
        self.set_flags(t, spec_version=version, spec_feedback=None, assumptions_posted=posted or None)
        if feedback:  # it was revised here, so what somebody brought is no longer the plan
            self.set_flags(t, given_plan=None)
        rec = self.f.path(self.f.spec.paths.runs) / t.key
        rec.mkdir(parents=True, exist_ok=True)
        (rec / f"spec-v{version}.json").write_text(spec.model_dump_json(indent=2))
        body = brevity.spec_comment(spec)
        A.save(self.con, t.key, "spec", body, self.clock())
        self.post(self.ticket(t.key), f"spec:{version}", body)
        self.transition(self.ticket(t.key), "awaiting-approval", "spec_posted", why=f"spec v{version}")

    def h_awaiting_approval(self, t: Ticket) -> None:
        revise = A.pending_revisions(self.con, t.key, "spec")
        if revise:  # a change/blocker comment on the spec artifact revises the spec
            fb = "; ".join(f"{c['type']} on line {c['line']}: {c['body']}" if c["line"] else c["body"] for c in revise)
            self.set_flags(t, spec_feedback=fb)
            return self.transition(self.ticket(t.key), "spec", "feedback", why="spec artifact comments")
        replies = self.replies(t)
        if not replies and t.flags.get("preapproved"):
            by = t.flags["preapproved"]
            self.set_flags(t, approved_by=by)
            return self.transition(self.ticket(t.key), "plan", "approved", why=f"covered by {by}")
        if not replies:
            return self.wait_timers(t)
        feedback = "\n".join(brevity.strip_commands(c.body) for c in replies).strip()
        if feedback:
            self.note_corrections(t, feedback, "corrected at /approve")
            t = self.ticket(t.key)
        for c in replies:
            if brevity.command(c.body) == "approve" and self.approval_ok(t, c, "approve"):
                self.set_flags(t, approved_by=c.author)
                self.record_clarify_evidence(self.ticket(t.key))
                return self.transition(self.ticket(t.key), "plan", "approved", why=f"/approve by {c.author}")
        if not feedback:
            return None  # only other commands (e.g. /trust): nothing to revise
        self.set_flags(t, spec_feedback=feedback)
        self.transition(self.ticket(t.key), "spec", "feedback", why="spec feedback")

    def note_corrections(self, t: Ticket, text: str, why: str, flag: str = "assumptions_corrected") -> list[str]:
        """Assumptions this reply or review corrects: recorded, and the clarification profile steps down (R5.3)."""
        spec = json.loads(t.spec_json) if t.spec_json else {}
        hits = clarify.corrected(spec.get("assumptions", []), text)
        if not hits:
            return []
        known = t.flags.get(flag, [])
        new = [a for a in hits if a not in known]
        if not new:
            return []
        self.set_flags(t, **{flag: known + new})
        if t.work_type:
            to = clarify.step_down(
                self.con, t.creator, t.repo, t.work_type, f"{why} on {t.key}", self.clock(), self.f.spec.clarification
            )
            db.event(self.con, t.key, "assumption_corrected", self.clock(), why=why, assumptions=new, new_level=to)
        return new

    def record_clarify_evidence(self, t: Ticket) -> None:
        """At /approve: this ticket's prediction hits (neutral questions only) and uncorrected assumptions."""
        if not t.work_type:
            return
        r = self.con.execute(
            "SELECT COALESCE(SUM(matched), 0), COUNT(*) FROM predictions WHERE ticket = ? AND leading = 0"
            " AND matched IS NOT NULL",
            (t.key,),
        ).fetchone()
        posted = t.flags.get("assumptions_posted", [])
        wrong = len(t.flags.get("assumptions_corrected", []))
        level = clarify.record_ticket(
            self.con,
            ticket=t.key,
            creator=t.creator,
            repo=t.repo,
            work_type=t.work_type,
            level=t.flags.get("clarify_level", "C0"),
            hits=r[0] + max(0, len(posted) - wrong),
            total=r[1] + len(posted),
            corrected_count=wrong,
            spec=self.f.spec.clarification,
            now=self.clock(),
        )
        db.event(self.con, t.key, "clarify_recorded", self.clock(), profile_level=level)

    def h_plan(self, t: Ticket) -> None:
        flags = t.flags
        feedback = flags.get("plan_feedback") or ""
        planner = planning_part.for_ticket(self, t, feedback)
        if planner is None:
            return planning_part.needed(self, t, feedback)
        lessons = self.lessons_for(t, "lead", kinds=("plan", "implement", "verify", "review"))
        globs = self.sensitive_globs(t)
        proposed = planner.plan(
            self.asks(t),
            Request(self.ticket_input(t), lessons),
            self.planned(t, steps=False),
            globs,
            feedback,
            self.planned(t) if feedback and t.plan_json else None,
        )
        plan: Plan = steps_of(proposed)  # the steps only: the criteria are the ones a person approved
        from .workspace import is_sensitive

        planned = [f for s in plan.subtasks for f in s.files] + list(flags.get("needs_sensitive") or [])
        if not plan.touches_sensitive and any(is_sensitive(f, globs) for f in planned):
            plan = plan.model_copy(update={"touches_sensitive": True})  # decided in code, never left to the model
        level = trust.get(self.con, t.creator, t.repo, self.f.spec.trust, self.clock())["level"]
        if t.flags.get("charter"):
            level = "L0"  # R6.1: a charter's tickets start at L0, whatever the owner's own trust
        if plan.touches_sensitive and level != "L0":
            trust.demote(self.con, t.creator, t.repo, "plan touches a sensitive path", self.clock(), self.f.spec.trust)
            level = trust.get(self.con, t.creator, t.repo, self.f.spec.trust, self.clock())["level"]
        kind, hours = trust.gate(level, plan, self.f.spec.trust)
        holds = extras.plan_holds(self, t, plan)
        if holds:  # a person reads this plan, whatever trust or the lane would have allowed
            kind, hours = "wait", None
        version = flags.get("plan_version", 0) + 1
        self.con.execute("UPDATE tickets SET plan_json = ? WHERE key = ?", (plan.model_dump_json(), t.key))
        self.set_flags(
            t, plan_version=version, plan_feedback=None, plan_gate=kind, plan_level=level, plan_holds=holds or None
        )
        if feedback:
            self.set_flags(t, given_plan=None)
        likely = forecast.forecast(self.con, self.ticket(t.key), plan, self.ctx.harness.name == "fake")
        self.set_flags(self.ticket(t.key), forecast=likely)
        said = forecast.lines(likely)
        A.save(self.con, t.key, "plan", A.plan_md(plan.model_dump()) + "".join(f"\n{x}\n" for x in said), self.clock())
        self.post(
            self.ticket(t.key),
            f"plan:{version}",
            brevity.plan_comment(plan, level, hours if kind == "veto" else None, holds, said),
        )
        self.transition(self.ticket(t.key), "awaiting-plan-approval", "plan_posted", why=f"plan v{version}, {level}")
        if kind == "info":
            self.approve_plan(self.ticket(t.key), by="L2 (informational)")

    def h_awaiting_plan_approval(self, t: Ticket) -> None:
        revise = A.pending_revisions(self.con, t.key, "plan")
        if revise:  # a change/blocker comment on the plan artifact: the Lead revises it with the comment in hand
            fb = "; ".join(f"{c['type']} on line {c['line']}: {c['body']}" if c["line"] else c["body"] for c in revise)
            self.set_flags(t, plan_feedback=fb, plan_revisions=t.flags.get("plan_revisions", 0) + 1)
            return self.transition(self.ticket(t.key), "plan", "plan_feedback", why="plan artifact comments")
        replies = self.replies(t)
        if not replies and t.flags.get("preapproved") and not t.flags.get("plan_holds"):
            return self.approve_plan(t, by=t.flags["preapproved"], record_trust=False)
        for c in replies:
            if brevity.command(c.body) == "approve-plan" and self.approval_ok(t, c, "approve-plan"):
                return self.approve_plan(t, by=c.author, person=True)
        feedback = "\n".join(brevity.strip_commands(c.body) for c in replies).strip()
        if feedback:
            self.set_flags(t, plan_feedback=feedback, plan_revisions=t.flags.get("plan_revisions", 0) + 1)
            return self.transition(self.ticket(t.key), "plan", "plan_feedback", why="plan feedback")
        if t.flags.get("plan_gate") == "veto":
            if (self.clock() - t.state_since) / 3600 >= self.f.spec.trust.veto_window_h:
                return self.approve_plan(t, by=f"L1 veto window ({self.f.spec.trust.veto_window_h:g}h) passed")
            return None
        return self.wait_timers(t)

    def approve_plan(self, t: Ticket, by: str, record_trust: bool = True, person: bool = False) -> None:
        if not person and t.flags.get("plan_holds"):  # the one place every automatic approval passes through
            return self.wait_timers(t)
        if not record_trust:  # no person saw this plan (a mission child): it is not trust evidence
            return self.transition(t, "implement", "plan_approved", why=f"plan approved by {by}")
        if by.startswith(("L1", "L2")):  # approved by earned trust, not by a person: a review rework demotes (LRN-3)
            self.set_flags(t, plan_trusted=by)
            t = self.ticket(t.key)
        trust.record_plan_outcome(
            self.con,
            t.creator,
            t.repo,
            approved_without_edits=t.flags.get("plan_revisions", 0) == 0,
            pattern_pass_rate=scoring.pass_rate(self.con, "pattern_conformance", t.creator, t.repo),
            review_pass_rate=scoring.pass_rate(self.con, "human_feedback", t.creator, t.repo),
            now=self.clock(),
            spec=self.f.spec.trust,
        )
        self.transition(t, "implement", "plan_approved", why=f"plan approved by {by}")

    def unblock(self, t: Ticket) -> None:
        if not self.replies(t, consume=False):
            return
        back = t.flags.get("blocked_from")
        if back not in HUMAN_WAIT_STATES:
            return
        self.transition(t, back, "creator_replied", why="creator replied")

    # ------------------------------------------------------------------ operator actions

    def resume(self, key: str, here: bool = False) -> str:
        """here=True resumes an escalated ticket where it stopped (plan, implement or verify) with fresh rework loops,
        instead of starting again from clarify."""
        retry.clear(self.con, key)
        t = self.ticket(key)
        with contextlib.suppress(HookBlocked):  # a hook may hold the move; the block is recorded and shown
            origin = t.flags.get("blocked_from")
            if t.state == "escalated" and here and origin in ("plan", "implement", "verify"):
                accepted = sorted({*t.flags.get("accepted_holds", []), *t.flags.get("check_holds", [])})
                self.set_flags(t, rework=0, accepted_holds=accepted or None, check_holds=None)
                self.transition(self.ticket(key), origin, "operator_resumed_here", why=f"operator resumed at {origin}")
            elif t.state == "escalated":
                self.transition(t, "clarify", "operator_resumed", why="operator resumed")
            elif t.state == "over-budget":
                self.transition(t, "plan", "budget_raised", why="operator raised the budget")
        self.con.execute("UPDATE tickets SET paused = 0 WHERE key = ?", (key,))
        return self.ticket(key).state
