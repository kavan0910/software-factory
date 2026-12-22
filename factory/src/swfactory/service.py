"""Operator actions (layer 06) shared by the CLI, the MCP server and the console, so all three do exactly the same
thing. None of them ticks the line: they write to the tracker and the state DB and set the `wake` flag, and the one
runner (`factory run`, or `factory console --run`) picks the work up at once.

    ops = Operator(load_factory("."))
    ops.start_ticket(key="FACT-12")             # assign an existing ticket to the bot
    ops.start_ticket(title="Export tasks as CSV", description="...", reporter="alice")
    ops.status("FACT-12") · ops.steer("FACT-12", "use the existing CSV helper") · ops.pause("FACT-12")
"""

from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

from . import db, guardrails, rag, retry
from . import metrics as M
from .config import Factory
from .tracker import LocalTracker, make_tracker


class Operator:
    def __init__(self, f: Factory, con=None, tracker=None, clock=time.time):
        self.f = f
        self.con = con or db.connect(f.path(f.spec.paths.state_db))
        self.tracker = tracker or make_tracker(f)
        self.clock = clock

    # ---------------------------------------------------------------- helpers

    def wake(self) -> None:
        db.set_control(self.con, "wake", "1")

    def _ticket(self, key: str):
        row = self.con.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
        if row is None:
            raise KeyError(f"no ticket {key} in the factory yet")
        return row

    # ---------------------------------------------------------------- knowledge base and guardrails

    def kb(self) -> rag.Store:
        spec = self.f.spec
        return rag.Store(
            self.con, rag.make_embedder(spec.rag.embedder, spec.rag.dim), spec.rag, spec.guardrails, self.clock
        )

    def kb_add(self, name: str, data: bytes, by: str = "operator") -> dict:
        try:
            doc = self.kb().add(name, data, uploaded_by=by)
        except rag.KnowledgeError as e:
            return {"ok": False, "error": str(e)}
        if not doc["duplicate"]:
            db.event(self.con, None, "kb_added", self.clock(), doc=doc["id"], name=doc["name"], chunks=doc["chunks"],
                     masked=doc["masked"])  # fmt: skip
        return {"ok": True, **doc}

    def kb_list(self) -> dict:
        store = self.kb()
        return {
            "enabled": self.f.spec.rag.enabled,
            "embedder": store.embedder.id,
            "stale": store.stale(),
            "chunks": store.count(),
            "supported": rag.SUPPORTED,
            "max_mb": rag.MAX_BYTES / 1e6,
            "docs": store.docs(),
        }

    def kb_remove(self, doc: int) -> dict:
        ok = self.kb().remove(doc)
        if ok:
            db.event(self.con, None, "kb_removed", self.clock(), doc=doc)
        return {"ok": ok, **({} if ok else {"error": f"no document {doc}"})}

    def kb_search(self, query: str, k: int | None = None) -> dict:
        return {"hits": [{**h.as_input(), "doc": h.doc} for h in self.kb().search(query, k=k)]}

    def kb_reindex(self) -> dict:
        return {"ok": True, "chunks": self.kb().reindex()}

    def guard_preview(self, text: str) -> dict:
        """What the guardrail would send to a model for this text (nothing is stored or logged)."""
        g = self.f.spec.guardrails
        if not g.enabled:
            return {"enabled": False, "masked": text, "counts": {}}
        m = guardrails.Masker(g.kinds, g.allow)
        return {"enabled": True, "masked": m.mask(text), "counts": m.report.counts}

    # ---------------------------------------------------------------- actions

    def start_ticket(
        self,
        key: str | None = None,
        title: str | None = None,
        description: str = "",
        reporter: str = "creator",
        issue_type: str = "Story",
        source: str = "mcp",
        project: str | None = None,
    ) -> dict:
        """Start an existing tracker ticket (assign it to the Factory Bot) or create one and start it."""
        bot = self.f.spec.tracker.bot
        if key:
            try:
                issue = self.tracker.get_issue(key)
            except KeyError:
                return {
                    "ok": False,
                    "error": f"{key} does not exist in the tracker. Give a title to create a new ticket instead.",
                }
            if isinstance(self.tracker, LocalTracker):
                self.tracker.assign(key, bot)
            elif self.f.spec.tracker.kind == "github":
                label = self.f.spec.tracker.github.label
                return {"ok": False, "error": f"add the label '{label}' to the issue on GitHub; the poller picks it up"}
            else:  # pragma: no cover - Jira: assignment is done in Jira (the poller picks it up)
                return {"ok": False, "error": "assign the ticket to the Factory Bot in Jira; the poller picks it up"}
        elif title:
            if not isinstance(self.tracker, LocalTracker):  # pragma: no cover
                return {"ok": False, "error": "creating tickets is only supported on the local tracker"}
            tracker_key = self.f.spec.tracker.projects[0]
            if project:  # a console ticket for a project is filed under that project's tracker key
                row = self.con.execute("SELECT tracker_keys FROM projects WHERE id = ?", (project,)).fetchone()
                if row is None or not row["tracker_keys"]:
                    return {"ok": False, "error": "that project has no tracker key to file the ticket under"}
                tracker_key = row["tracker_keys"].split(",")[0]
            issue = self.tracker.create(tracker_key, title, description, reporter, issue_type, assignee=bot)
            key = issue.key
        else:
            return {"ok": False, "error": "give a ticket key, or a title to create one"}
        db.set_control(self.con, f"source:{key}", source)
        self.wake()
        return {
            "ok": True,
            "key": key,
            "title": issue.title,
            "note": "assigned to the Factory Bot; the runner picks it up",
        }

    def status(self, key: str | None = None) -> dict:
        if not key:
            rows = self.con.execute("SELECT key, state, title, flags_json FROM tickets ORDER BY created_at").fetchall()
            return {
                "line": "paused" if db.get_control(self.con, "paused") == "1" else "running",
                "held_states": [x for x in db.get_control(self.con, "hold").split(",") if x],
                "runner": self.runner_status(),
                "tickets": [
                    {
                        "key": r["key"],
                        "state": r["state"],
                        "title": r["title"],
                        "cost_usd": round(db.spent_usd(self.con, r["key"]), 4),
                        "pr": (json.loads(r["flags_json"] or "{}").get("pr") or {}).get("url"),
                    }
                    for r in rows
                ],
            }
        t = self._ticket(key)
        flags = json.loads(t["flags_json"] or "{}")
        trans = self.con.execute(
            "SELECT from_state, to_state, why, at FROM transitions WHERE ticket = ? ORDER BY id DESC LIMIT 8", (key,)
        ).fetchall()
        bot_comments = []
        with contextlib.suppress(Exception):
            bot_comments = [c.body for c in self.tracker.comments(key) if c.author == self.tracker.bot][-1:]
        return {
            "key": key,
            "title": t["title"],
            "state": t["state"],
            "paused": bool(t["paused"]),
            "waiting_on": "a person"
            if self.f.blueprint.states[t["state"]].human or retry.is_held(flags.get("error"), t["state"])
            else "the factory",
            "error": flags.get("error") if (flags.get("error") or {}).get("state") == t["state"] else None,
            "cost_usd": round(db.spent_usd(self.con, key), 4),
            "pr": (flags.get("pr") or {}).get("url"),
            "recent": [f"{r['from_state'] or '·'} -> {r['to_state']} ({r['why']})" for r in trans][::-1],
            "last_factory_comment": bot_comments[0] if bot_comments else None,
            "mission": __import__("swfactory.missions", fromlist=["view"]).view(self.con, key),
            "held_by_hook": flags.get("hook_block")
            if (flags.get("hook_block") or {}).get("from") == t["state"]
            else None,
            "sealed": {k: v for k, v in (flags.get("sealed") or {}).items() if k != "digest"} or None,
            "unread_notes": self.con.execute(
                "SELECT COUNT(*) FROM steer_notes WHERE ticket = ? AND read_at IS NULL", (key,)
            ).fetchone()[0],
        }

    def hooks(self, key: str | None = None, limit: int = 100) -> dict:
        """Declared hooks and recent runs (pass and fail), plus any ticket a hook is holding."""
        from . import hooks as H

        if key:
            self._ticket(key)
        held = []
        for r in self.con.execute("SELECT key, state, flags_json FROM tickets").fetchall():
            b = json.loads(r["flags_json"] or "{}").get("hook_block")
            if b and b["from"] == r["state"]:
                held.append({"key": r["key"], **b})
        declared = [
            {
                "scope": scope,
                "name": h.name,
                "desc": h.desc,
                "blocking": h.blocking,
                "paths": h.paths,
                "trigger": h.trigger.model_dump(by_alias=True, exclude_none=True, exclude_defaults=True),
                "run": h.run,
            }
            for repo in [None, *self.f.spec.repos]
            for scope, h in H.declared(self.f, repo)
            if repo is None or scope != "factory"
        ]
        return {"declared": declared, "held": held, "runs": H.runs(self.con, key, limit)}

    def retry_hooks(self, key: str, by: str = "operator") -> dict:
        from . import hooks as H

        self._ticket(key)
        r = H.request_retry(self.con, key, by, self.clock())
        if r["ok"]:
            self.wake()
        return r

    def tpm_note(self, key: str, note: str, by: str = "operator") -> dict:
        from . import hooks as H

        self._ticket(key)
        r = H.add_tpm_note(self.con, key, note, by, self.clock())
        if r["ok"]:
            self.wake()
        return r

    def mission(self, key: str) -> dict:
        from . import missions

        self._ticket(key)
        v = missions.view(self.con, key)
        return v or {"ok": False, "error": f"{key} is not a mission"}

    def mission_refile(self, key: str, child: str, by: str = "operator") -> dict:
        from . import missions

        self._ticket(key)
        r = missions.refile(self.con, key, child, by, self.clock())
        if r["ok"]:
            self.wake()
        return r

    def releases(self, limit: int = 30) -> list[dict]:
        rows = self.con.execute("SELECT * FROM releases ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                **{k: r[k] for k in r.keys() if k != "canary_json"},  # noqa: SIM118 (sqlite3.Row iterates values)
                "breach": json.loads(r["canary_json"]).get("breach", []),
            }
            for r in rows
        ]

    def incidents(self) -> list[dict]:
        out = []
        for r in self.con.execute("SELECT * FROM incidents ORDER BY id DESC").fetchall():
            ev = json.loads(r["evidence_json"])
            out.append(
                {
                    **{k: r[k] for k in r.keys() if k != "evidence_json"},  # noqa: SIM118
                    "mttr_h": round((r["resolved_at"] - r["opened_at"]) / 3600, 3) if r["resolved_at"] else None,
                    "breach": ev.get("breach", []),
                    "repro": ev.get("repro", []),
                }
            )
        return out

    def recipes(self) -> list[dict]:
        from . import recipes

        return recipes.status(self.f, self.con)

    def recipe_set(self, name: str, active: bool) -> dict:
        if name not in self.f.recipes:
            raise KeyError(f"no recipe {name} in {self.f.spec.automations_dir}/")
        self.con.execute("INSERT OR IGNORE INTO recipes (name) VALUES (?)", (name,))
        self.con.execute(
            "UPDATE recipes SET status = ?, retired_reason = ? WHERE name = ?",
            ("active" if active else "retired", None if active else "retired by a person", name),
        )
        if active:  # a fresh start: earlier closed PRs no longer count against it
            self.con.execute(
                "UPDATE recipe_runs SET settled = 'acknowledged' WHERE recipe = ? AND settled = 'closed'", (name,)
            )
        return {"ok": True, "recipe": name, "status": "active" if active else "retired"}

    def artifacts(self, key: str) -> list[dict]:
        from . import artifacts

        self._ticket(key)
        return artifacts.versions(self.con, key)

    def comment_artifact(
        self, key: str, kind: str, version: int, line: int | None, type_: str, body: str, by: str = "operator"
    ) -> dict:
        from . import artifacts

        self._ticket(key)
        r = artifacts.comment(self.con, key, kind, version, line, type_, body, by, self.clock())
        self.wake()
        return r

    def charters(self) -> list[dict]:
        from . import charters

        return charters.status(self.f, self.con)

    def charter_set(self, name: str, active: bool) -> dict:
        if name not in self.f.charters:
            raise KeyError(f"no charter {name} in {self.f.spec.charters_dir}/")
        self.con.execute("INSERT OR IGNORE INTO charters (name) VALUES (?)", (name,))
        self.con.execute(
            "UPDATE charters SET status = ?, paused_reason = ?, rejected_streak = CASE WHEN ? THEN 0"
            " ELSE rejected_streak END WHERE name = ?",
            ("active" if active else "paused", None if active else "paused by a person", active, name),
        )
        if active:
            self.con.execute(  # a resumed charter starts a fresh streak: earlier rejections are settled
                "UPDATE charter_tickets SET outcome = 'acknowledged' WHERE charter = ? AND outcome = 'rejected'",
                (name,),
            )
        db.event(self.con, None, "charter_resumed" if active else "charter_paused", self.clock(), charter=name)
        self.wake()
        return {
            "ok": True,
            "charter": name,
            "status": "active" if active else "paused",
            "enabled": self.f.charters[name].enabled,
        }

    def sentry_add(self, title: str, culprit: str = "", count: int = 1) -> dict:
        from .sentry import LocalSentry

        if self.f.spec.sentry.kind != "local":
            return {"ok": False, "error": "sentry.kind is api: issues come from Sentry itself"}
        sid = LocalSentry(self.con, self.f.spec.sentry.project, self.clock).add(title, culprit, count=count)
        return {"ok": True, "id": sid, "stand_in": True}

    def runner_status(self) -> dict:
        beat = float(db.get_control(self.con, "runner_heartbeat", "0") or 0)
        age = self.clock() - beat if beat else None
        return {"alive": age is not None and age < 30, "last_beat_s_ago": None if age is None else round(age, 1)}

    def steer(self, key: str, note: str, by: str = "operator") -> dict:
        self._ticket(key)
        if not note.strip():
            return {"ok": False, "error": "empty note"}
        cur = self.con.execute(
            "INSERT INTO steer_notes (ticket, note, by, at) VALUES (?, ?, ?, ?)", (key, note.strip(), by, self.clock())
        )
        db.event(self.con, key, "steer", self.clock(), by=by, chars=len(note))
        self.wake()
        return {"ok": True, "note_id": cur.lastrowid, "delivered": "at the ticket's next agent turn"}

    def pause(self, key: str | None = None) -> dict:
        if key:
            self._ticket(key)
            self.con.execute("UPDATE tickets SET paused = 1 WHERE key = ?", (key,))
            db.event(self.con, key, "paused", self.clock())
            return {"ok": True, "paused": key}
        db.set_control(self.con, "paused", "1")
        return {"ok": True, "paused": "the whole line"}

    def resume(self, key: str | None = None) -> dict:
        if key:
            self._ticket(key)
            self.con.execute("UPDATE tickets SET paused = 0 WHERE key = ?", (key,))
            retry.clear(self.con, key)  # a ticket held after repeated errors tries again
            db.event(self.con, key, "resumed", self.clock())
        else:
            db.set_control(self.con, "paused", "0")
        self.wake()
        return {"ok": True, "resumed": key or "the whole line"}

    def report(self, key: str) -> dict:
        t = self._ticket(key)
        p = self.f.path(self.f.spec.paths.runs) / key / "report.md"
        if p.exists():
            return {"key": key, "state": t["state"], "report": p.read_text()}
        scores = [
            dict(r)
            for r in self.con.execute(
                "SELECT scorer, score, passed, reason FROM scores WHERE ticket = ? ORDER BY scorer", (key,)
            )
        ]
        return {"key": key, "state": t["state"], "report": None, "status": self.status(key), "scores": scores}

    def metrics(self) -> dict:
        m = M.compute(self.con)
        m.pop("per_ticket", None)
        return m

    def answer(self, key: str, text: str, author: str | None = None) -> dict:
        """Reply on the ticket as its creator (local tracker only): answers, /approve, /approve-plan."""
        if not isinstance(self.tracker, LocalTracker):  # pragma: no cover
            where = "on the GitHub issue" if self.f.spec.tracker.kind == "github" else "in Jira"
            return {"ok": False, "error": f"reply {where}; the poller reads it"}
        issue = self.tracker.get_issue(key)
        c = self.tracker.add_comment(key, text, author=author or issue.reporter)
        self.wake()
        return {"ok": True, "comment": c.id, "as": author or issue.reporter}

    def run_benchmark(self, suite: str) -> dict:
        from . import bench

        data = bench.run_suite(self.f, self.con, suite)
        return {
            "run_id": data["run_id"],
            "stage": data["stage"],
            "summary": data["summary"],
            "winner": bench.winner(data),
            "scripted": data["scripted"],
            "report": str(Path(data["report"])),
        }
