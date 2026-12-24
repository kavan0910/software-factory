"""Charter Managers (Phase 9, R6.1): a standing goal with machine-checkable objectives, checked on a heartbeat.

On each beat (inside the runner's tick, so it holds the line's lease) the orchestrator:
1. settles the outcomes of tickets the charter filed (landed, or rejected: the `rejected` state or a PR closed
   without merging), and pauses the charter after `max_rejected_in_a_row` rejections;
2. measures every objective in code (a Sentry query, a command on a fresh checkout of main, a factory metric);
3. asks the manager (an offline agent with no tools and no worktree: it can't edit code) what to file;
4. files those tickets itself, deduplicated against the charter's open tickets and capped by the scope, with the
   charter's owner as creator, so they run the whole line at trust L0 (the plan gate always waits for a person);
5. appends to the wiki and the progress history in runs/charters/<name>/.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import db
from . import metrics as M
from .config import CharterSpec, ObjectiveSpec
from .harness import run_agent
from .schemas import CharterActions
from .sentry import make_sentry, signal_id

LANDED = ("merged", "monitor", "done")


def charter_dir(f, name: str) -> Path:
    d = f.path(f.spec.paths.runs) / "charters" / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _dotted(d: dict, path: str):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _met(value, op: str, target: float) -> bool:
    if value is None:
        return False
    return value <= target if op == "<=" else value >= target


def status(f, con) -> list[dict]:
    """Every charter with its last measured objectives, progress history and tickets (console, CLI, MCP)."""
    out = []
    for name, ch in f.charters.items():
        row = con.execute("SELECT * FROM charters WHERE name = ?", (name,)).fetchone()
        hist_file = f.path(f.spec.paths.runs) / "charters" / name / "status.json"
        history = json.loads(hist_file.read_text()).get("history", []) if hist_file.exists() else []
        tickets = [
            dict(r)
            for r in con.execute(
                "SELECT ct.ticket, ct.objective, ct.signal, ct.outcome, ct.filed_at, t.state FROM charter_tickets ct"
                " LEFT JOIN tickets t ON t.key = ct.ticket WHERE ct.charter = ? ORDER BY ct.filed_at",
                (name,),
            )
        ]
        out.append(
            {
                "name": name,
                "title": ch.title,
                "owner": ch.owner,
                "repo": ch.repo,
                "enabled": ch.enabled,
                "heartbeat_min": ch.heartbeat_min,
                "status": (row["status"] if row else "never run") if ch.enabled else "disabled",
                "paused_reason": row["paused_reason"] if row else None,
                "last_beat_at": row["last_beat_at"] if row else None,
                "beats": row["beats"] if row else 0,
                "rejected_streak": row["rejected_streak"] if row else 0,
                "objectives": json.loads(row["objectives_json"])
                if row
                else [{"id": o.id, "desc": o.desc, "met": None} for o in ch.objectives],
                "history": history[-60:],
                "tickets": tickets,
            }
        )
    return out


class CharterHandlers:
    """Mixed into the Orchestrator (needs: f, con, clock, tracker, workspace, runner, ctx)."""

    def charters_tick(self) -> list[str]:
        beaten = []
        now = self.clock()
        for name, ch in self.f.charters.items():
            if not ch.enabled:
                continue
            row = self._charter_row(name)
            if row["status"] != "active":
                continue
            if row["last_beat_at"] is not None and now - row["last_beat_at"] < ch.heartbeat_min * 60:
                continue
            try:
                self.charter_beat(name)
                beaten.append(name)
            except Exception as e:  # recorded; the next heartbeat tries again
                db.event(self.con, None, "charter_error", now, charter=name, error=f"{type(e).__name__}: {e}")
                self.con.execute("UPDATE charters SET last_beat_at = ? WHERE name = ?", (now, name))
        return beaten

    def _charter_row(self, name: str):
        self.con.execute("INSERT OR IGNORE INTO charters (name) VALUES (?)", (name,))
        return self.con.execute("SELECT * FROM charters WHERE name = ?", (name,)).fetchone()

    # ------------------------------------------------------------------ measuring

    def measure(self, ch: CharterSpec, o: ObjectiveSpec) -> dict:
        res = {"id": o.id, "desc": o.desc, "kind": o.kind, "op": o.op, "target": o.target, "evidence": []}
        if o.kind == "sentry":
            owned = {  # alerts an incident already handles: its hot-fix is filed, so the charter files nothing
                r[0]
                for r in self.con.execute(
                    "SELECT sentry_id FROM incidents WHERE status != 'resolved' AND sentry_id IS NOT NULL"
                )
            }
            issues = [i for i in make_sentry(self.f, self.con, self.clock).issues(o.query) if i["id"] not in owned]
            res["value"] = len(issues)
            res["evidence"] = [
                {
                    "signal": f"sentry:{i['id']}",
                    "title": i["title"],
                    "detail": f"Sentry issue {i['id']}: {i['title']} in {i['culprit'] or 'unknown'}, "
                    f"{i['count']} events",
                }
                for i in issues[:10]
            ]
        elif o.kind == "security":
            if self.security is None:  # "no open flaws" must not be met because nobody looks
                raise ValueError(f"{o.id}: this factory has no security part, so nobody can say")
            res.update(self.security.goal(ch.repo, o.severity))
            project = ch.scope.project or self.f.spec.tracker.projects[0]
            public = getattr(self.tracker, "public", None)
            if res["evidence"] and public and public(project):
                res["evidence"] = []  # the flaws are not fixed yet: a public ticket would tell everyone
                db.event(self.con, None, "charter_kept_private", self.clock(), charter=ch.name, open=res["value"])
        elif o.kind == "command":
            repo = self.f.spec.repos[ch.repo]
            name = f"charter-{ch.name}"
            path = self.workspace.base_checkout(repo.url, repo.default_branch, name=name)
            self.runner.prepare(name, path)
            try:
                r = self.runner.run(name, o.run, self.f.spec.runner.timeout_s)
            finally:
                self.runner.release(name)
            res["value"] = 0 if r.ok else 1
            if not r.ok:
                res["evidence"] = [{"signal": f"command:{o.id}", "title": o.desc, "detail": r.tail(15)}]
        else:
            if getattr(self, "_metrics", None) is None:  # computed once per tick, however many charters ask (PERF-1)
                self._metrics = M.compute(self.con)
            value = _dotted(self._metrics, o.metric)
            res["value"] = value
            if not _met(value, o.op, o.target):
                res["evidence"] = [
                    {
                        "signal": f"metric:{o.id}",
                        "title": o.desc,
                        "detail": f"{o.metric} = {value} (target {o.op} {o.target:g})",
                    }
                ]
        res["met"] = _met(res["value"], o.op, o.target)
        return res

    # ------------------------------------------------------------------ one heartbeat

    def settle_outcomes(self, ch: CharterSpec) -> int:
        """Landed or rejected, for tickets this charter filed; returns the run of rejections at the end."""
        sentry = None
        for r in self.con.execute(
            "SELECT ct.*, t.state, t.flags_json FROM charter_tickets ct LEFT JOIN tickets t ON t.key = ct.ticket"
            " WHERE ct.charter = ? AND ct.outcome = 'open'",
            (ch.name,),
        ).fetchall():
            flags = json.loads(r["flags_json"] or "{}")
            outcome = None
            if r["state"] in LANDED and not flags.get("rolled_back"):
                outcome = "landed"
            elif r["state"] == "rejected" or flags.get("pr_closed") or flags.get("rolled_back"):
                outcome = "rejected"
            if not outcome:
                continue
            self.con.execute("UPDATE charter_tickets SET outcome = ? WHERE ticket = ?", (outcome, r["ticket"]))
            db.event(self.con, r["ticket"], "charter_outcome", self.clock(), charter=ch.name, outcome=outcome)
            sid = signal_id(r["signal"])
            if outcome == "landed" and sid:
                sentry = sentry or make_sentry(self.f, self.con, self.clock)
                sentry.resolve(sid, by=f"{r['ticket']} merged")  # the stand-in's "resolved in commit"
        streak = 0
        for r in self.con.execute(
            "SELECT outcome FROM charter_tickets WHERE charter = ? AND outcome != 'open' ORDER BY filed_at DESC",
            (ch.name,),
        ):
            if r["outcome"] != "rejected":
                break
            streak += 1
        return streak

    def charter_beat(self, name: str) -> dict:
        ch = self.f.charters[name]
        now = self.clock()
        self._charter_row(name)
        d = charter_dir(self.f, name)
        streak = self.settle_outcomes(ch)
        self.con.execute("UPDATE charters SET rejected_streak = ? WHERE name = ?", (streak, name))
        if streak >= ch.max_rejected_in_a_row:
            why = f"{streak} tickets in a row were rejected"
            self.con.execute(
                "UPDATE charters SET status = 'paused', paused_reason = ?, last_beat_at = ? WHERE name = ?",
                (why, now, name),
            )
            self._wiki(d, now, f"Paused: {why}. A person resumes it with `factory charter resume {name}`.")
            db.event(self.con, None, "charter_paused", now, charter=name, reason=why)
            if self.notify:
                self.notify(f"Factory: charter {name} paused", why)
            return {"charter": name, "paused": why}
        objectives = [self.measure(ch, o) for o in ch.objectives]
        open_rows = self.con.execute(
            "SELECT ct.ticket, ct.objective, ct.signal, t.state FROM charter_tickets ct LEFT JOIN tickets t"
            " ON t.key = ct.ticket WHERE ct.charter = ? AND ct.outcome = 'open'",
            (name,),
        ).fetchall()
        open_tickets = [dict(r) for r in open_rows]
        recent = [
            dict(r)
            for r in self.con.execute(
                "SELECT ticket, objective, outcome FROM charter_tickets WHERE charter = ? AND outcome != 'open'"
                " ORDER BY filed_at DESC LIMIT 5",
                (name,),
            )
        ]
        wiki = (d / "wiki.md").read_text()[-3000:] if (d / "wiki.md").exists() else ""
        filed, dropped, cost = [], [], 0.0
        # A security goal with nothing left to file (every flaw has its ticket) needs no model call.
        unmet = {o["id"] for o in objectives if not o["met"] and (o["evidence"] or o["kind"] != "security")}
        if unmet:  # nothing to do when every objective is met: no model call, no spend
            out, usage = run_agent(
                self.ctx,
                ticket=f"charter-{name}",
                role="charter",
                stage="charter",
                inputs={
                    "charter": {"name": name, "title": ch.title, "repo": ch.repo, "scope": ch.scope.model_dump()},
                    "objectives": objectives,
                    "open_tickets": open_tickets,
                    "recent_outcomes": recent,
                    "wiki_tail": wiki,
                },
                budgeted=False,
            )
            cost = usage.cost_usd
            actions: CharterActions = out
            if cost > ch.scope.budget_usd_per_heartbeat:
                why = f"the heartbeat cost ${cost:.2f}, over its ${ch.scope.budget_usd_per_heartbeat:.2f} budget"
                self.con.execute("UPDATE charters SET status = 'paused', paused_reason = ? WHERE name = ?", (why, name))
                db.event(self.con, None, "charter_paused", now, charter=name, reason=why)
                actions = CharterActions(tickets=[], wiki=f"Paused before filing: {why}.")
            filed, dropped = self._file(ch, actions, unmet, open_tickets)
            note = actions.wiki
        else:
            waiting = any(not o["met"] for o in objectives)
            note = "Nothing new to file: open flaws have their tickets." if waiting else "Every objective is met."
        met = sum(o["met"] for o in objectives)
        self.con.execute(
            "UPDATE charters SET last_beat_at = ?, beats = beats + 1, objectives_json = ? WHERE name = ?",
            (
                now,
                json.dumps(
                    [{k: o[k] for k in ("id", "desc", "kind", "value", "target", "op", "met")} for o in objectives]
                ),
                name,
            ),
        )
        hist_file = d / "status.json"
        hist = json.loads(hist_file.read_text()) if hist_file.exists() else {"history": []}
        hist["history"].append(
            {
                "at": now,
                "met": met,
                "total": len(objectives),
                "values": {o["id"]: o["value"] for o in objectives},
                "filed": filed,
            }
        )
        hist_file.write_text(json.dumps(hist, indent=2, default=str))
        lines = [f"{met}/{len(objectives)} objectives met."]
        lines += [
            f"- {o['id']}: {o['value']} (target {o['op']} {o['target']:g}) {'met' if o['met'] else 'NOT met'}"
            for o in objectives
        ]
        if filed:
            lines.append("Filed: " + ", ".join(filed))
        if dropped:
            lines.append("Not filed: " + "; ".join(dropped))
        if note:
            lines.append(note)
        self._wiki(d, now, "\n".join(lines))
        db.event(
            self.con,
            None,
            "charter_beat",
            now,
            charter=name,
            met=met,
            total=len(objectives),
            filed=filed,
            cost=round(cost, 5),
        )
        return {"charter": name, "met": met, "total": len(objectives), "filed": filed, "dropped": dropped}

    def _file(self, ch: CharterSpec, actions: CharterActions, unmet: set, open_tickets: list) -> tuple[list, list]:
        filed, dropped = [], []
        seen = {(o["objective"], o["signal"]) for o in open_tickets}
        # A fix that landed recently counts too: real Sentry resolves an issue only once the fix is released, so
        # until then the same evidence must not file the same ticket again.
        grace = self.clock() - 7 * 86400
        seen |= {
            (r["objective"], r["signal"])
            for r in self.con.execute(
                "SELECT objective, signal FROM charter_tickets WHERE charter = ? AND outcome = 'landed'"
                " AND filed_at >= ?",
                (ch.name, grace),
            )
        }
        room = ch.scope.max_open_tickets - len(open_tickets)
        project = ch.scope.project or self.f.spec.tracker.projects[0]
        for tk in actions.tickets:
            if tk.objective not in unmet:
                dropped.append(f"{tk.title} (objective {tk.objective} is met or unknown)")
                continue
            if (tk.objective, tk.signal) in seen:
                dropped.append(f"{tk.title} (already filed for {tk.signal or tk.objective})")
                continue
            if room <= 0:
                dropped.append(f"{tk.title} (at the open-ticket cap of {ch.scope.max_open_tickets})")
                continue
            desc = (
                f"{tk.description}\n\nFiled by the {ch.name} charter ({ch.title}) for objective {tk.objective}"
                f"{f' (evidence {tk.signal})' if tk.signal else ''}."
            )
            issue = self.tracker.create(
                project, tk.title, desc, ch.owner, ch.scope.issue_type, assignee=self.f.spec.tracker.bot
            )
            self.con.execute(
                "INSERT INTO charter_tickets (charter, ticket, objective, signal, filed_at) VALUES (?, ?, ?, ?, ?)",
                (ch.name, issue.key, tk.objective, tk.signal, self.clock()),
            )
            db.set_control(self.con, f"source:{issue.key}", f"charter:{ch.name}")
            if self.security is not None:
                self.security.filed(tk.signal, issue.key)
            db.event(
                self.con,
                issue.key,
                "charter_filed",
                self.clock(),
                charter=ch.name,
                objective=tk.objective,
                signal=tk.signal,
            )
            seen.add((tk.objective, tk.signal))
            room -= 1
            filed.append(issue.key)
        return filed, dropped

    @staticmethod
    def _wiki(d: Path, at: float, text: str) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
        with (d / "wiki.md").open("a") as fh:
            fh.write(f"\n## {stamp}\n\n{text}\n")
