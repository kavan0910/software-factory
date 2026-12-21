"""Missions (Phase 9, R6.2): an oversized ticket becomes child tickets with dependencies and ordered milestones.

    clarify (TPM: oversized) -> mission-plan (Lead) -> awaiting-mission-approval (/approve-mission) -> mission -> done

At approval QA seals each milestone's scenarios (from the milestone goals; nobody building a child sees them). The
parent then waits in `mission`: each tick it files the current milestone's children whose dependencies have landed
(lazily, so every child branches from a main that already has what it needs), and when all of a milestone's children
have landed it fetches main, runs that milestone's sealed scenarios (and every closed milestone's again) on a fresh
checkout, and closes the milestone only if they pass. Milestones close in order; the parent is done after the last.

Children run the normal blueprint. The mission approval covers their scope, so they ask no questions and their spec
and plan are approved by the mission; the PR review gate stays: a person merges every child.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import db, projects
from . import sealed as S
from . import verify as V
from .profile import load_profile_at
from .schemas import MissionPlan
from .workspace import _git

LANDED = ("merged", "monitor", "done")
STUCK = ("rejected", "escalated", "blocked", "over-budget")


def validate(plan: MissionPlan, repos: list[str] | None = None) -> list[str]:
    """The graph checks the model is not trusted with. `repos`: the project's repos, when it has several."""
    out = []
    if repos is not None:
        out += [
            f"{c.id} names repo '{c.repo}', which is not one of this project's repos"
            for c in plan.children
            if c.repo and c.repo not in repos
        ]
    ms = [m.id for m in plan.milestones]
    kids = {c.id: c for c in plan.children}
    if len(plan.children) < 2:
        out.append("a mission needs at least 2 child tickets")
    if not ms:
        out.append("a mission needs at least 1 milestone")
    if len(set(ms)) != len(ms) or len(kids) != len(plan.children):
        out.append("milestone and child ids must be unique")
    order = {m: i for i, m in enumerate(ms)}
    for c in plan.children:
        if c.milestone not in order:
            out.append(f"{c.id} is in unknown milestone {c.milestone}")
        for d in c.depends_on:
            if d not in kids:
                out.append(f"{c.id} depends on unknown child {d}")
            elif kids[d].milestone in order and c.milestone in order and order[kids[d].milestone] > order[c.milestone]:
                out.append(f"{c.id} depends on {d}, which is in a later milestone")
    for m in ms:
        if not any(c.milestone == m for c in plan.children):
            out.append(f"milestone {m} has no child tickets")
    seen, stack = set(), set()

    def cyclic(k: str) -> bool:
        if k in stack:
            return True
        if k in seen or k not in kids:
            return False
        stack.add(k)
        hit = any(cyclic(d) for d in kids[k].depends_on)
        stack.discard(k)
        seen.add(k)
        return hit

    if any(cyclic(k) for k in kids):
        out.append("the dependencies have a cycle")
    return out


def render(key: str, plan: MissionPlan) -> str:
    lines = [
        f"Too large for one change, so here is a mission: {len(plan.children)} tickets in "
        f"{len(plan.milestones)} milestones. {plan.summary}".strip(),
        "Reply /approve-mission to start it, or reply with what to change.",
        "",
        "Milestones close in order, each only when its sealed checks pass on main:",
    ]
    for m in plan.milestones:
        lines.append(f"{m.id} · {m.title}: {m.goal}")
        for c in plan.children:
            if c.milestone == m.id:
                after = f" (after {', '.join(c.depends_on)})" if c.depends_on else ""
                lines.append(f"  {c.id} · {c.title}{after}")
    return "\n".join(lines)


def view(con, key: str) -> dict | None:
    """The mission graph for the console, CLI and MCP (no sealed content)."""
    ms = con.execute("SELECT * FROM mission_milestones WHERE parent = ? ORDER BY ord", (key,)).fetchall()
    if not ms:
        return None
    kids = con.execute("SELECT * FROM mission_children WHERE parent = ? ORDER BY ord", (key,)).fetchall()
    states = {
        r["key"]: r["state"]
        for r in con.execute(
            "SELECT key, state FROM tickets WHERE key IN (SELECT ticket FROM mission_children WHERE parent = ?)", (key,)
        )
    }
    plan = {}
    row = con.execute("SELECT flags_json FROM tickets WHERE key = ?", (key,)).fetchone()
    if row:
        plan = {c["id"]: c for c in json.loads(row["flags_json"] or "{}").get("mission_plan", {}).get("children", [])}
    return {
        "parent": key,
        "milestones": [
            {
                "id": m["milestone"],
                "title": m["title"],
                "goal": m["goal"],
                "status": m["status"],
                "closed_at": m["closed_at"],
                "sealed": {k: v for k, v in json.loads(m["sealed_json"]).items() if k != "digest"},
                "last_check": json.loads(m["result_json"]),
            }
            for m in ms
        ],
        "children": [
            {
                "id": c["child_id"],
                "title": c["title"],
                "milestone": c["milestone"],
                "depends_on": json.loads(c["depends_on"]),
                "ticket": c["ticket"],
                "repo": plan.get(c["child_id"], {}).get("repo", ""),
                "state": states.get(c["ticket"]) if c["ticket"] else None,
                "status": c["status"],
            }
            for c in kids
        ],
    }


def refile(con, parent: str, cid: str, by: str, at: float) -> dict:
    """A child that was rejected or whose PR was closed: forget its ticket, so the mission files it afresh."""
    row = con.execute("SELECT * FROM mission_children WHERE parent = ? AND child_id = ?", (parent, cid)).fetchone()
    if row is None:
        raise KeyError(f"no child {cid} in mission {parent}")
    if row["status"] == "landed":
        return {"ok": False, "error": f"{cid} already landed"}
    con.execute(
        "UPDATE mission_children SET status = 'waiting', ticket = NULL, filed_at = NULL WHERE parent = ?"
        " AND child_id = ?",
        (parent, cid),
    )
    db.event(con, parent, "mission_child_refiled", at, child=cid, old=row["ticket"], by=by)
    return {"ok": True, "child": cid, "old_ticket": row["ticket"], "next": "filed again on the next tick"}


class MissionHandlers:
    """Mixed into the Orchestrator (needs: f, con, clock, tracker, workspace, runner, agent, post, transition,
    set_flags, ticket, ticket_input, run_dir, repo_spec)."""

    # ------------------------------------------------------------------ plan and approval

    def h_mission_plan(self, t) -> None:
        inputs = {"ticket": self.ticket_input(t), "modules": t.flags.get("modules", [])}
        repos = projects.project_repo_names(self.con, projects.ticket_project(self.con, t.key))
        if len(repos) > 1:
            inputs["repos"] = repos
        if t.flags.get("mission_feedback"):
            inputs["feedback"] = t.flags["mission_feedback"]
        plan: MissionPlan = self.agent(t, "lead", "mission-plan", inputs)
        if plan.oversized:
            self.post(
                t,
                "rejected",
                f"This ticket is too large to build, even as a mission: "
                f"{plan.reason or 'please split it into smaller tickets'}.",
            )
            return self.transition(self.ticket(t.key), "rejected", "oversized", why=plan.reason)
        problems = validate(plan, repos if len(repos) > 1 else None)
        if problems:
            db.event(self.con, t.key, "mission_invalid", self.clock(), problems=problems)
            self.post(
                t,
                f"mission-invalid:{len(problems)}:{problems[0][:40]}",
                "Escalated: the Lead's mission plan is not a valid graph (" + "; ".join(problems) + ").",
                mention=False,
            )
            return self.transition(self.ticket(t.key), "escalated", why="invalid mission plan")
        version = t.flags.get("mission_version", 0) + 1
        (self.run_dir(t) / f"mission-v{version}.json").write_text(plan.model_dump_json(indent=2))
        self.set_flags(t, mission_plan=plan.model_dump(), mission_version=version, mission_feedback=None)
        self.post(t, f"mission:{version}", render(t.key, plan))
        self.transition(
            self.ticket(t.key),
            "awaiting-mission-approval",
            "mission_posted",
            why=f"mission v{version}: {len(plan.children)} tickets",
        )

    def h_awaiting_mission_approval(self, t) -> None:
        from . import brevity

        if t.flags.get("mission_approved_by"):  # approved, but starting failed last time: finish it, don't re-ask
            return self.enter_mission(t, t.flags["mission_approved_by"])
        replies = self.replies(t)
        if not replies:
            return self.wait_timers(t)
        for c in replies:
            if brevity.command(c.body) == "approve-mission" and self.approval_ok(t, c, "approve-mission"):
                self.set_flags(t, mission_approved_by=c.author)
                return self.enter_mission(self.ticket(t.key), c.author)
        feedback = "\n".join(brevity.strip_commands(c.body) for c in replies).strip()
        if not feedback:
            return None
        self.set_flags(t, mission_feedback=feedback)
        self.transition(self.ticket(t.key), "mission-plan", "mission_feedback", why="mission feedback")

    def main_checkout(self, t) -> Path:
        repo = self.repo_spec(t)
        return self.workspace.base_checkout(repo.url, repo.default_branch, name=f"{t.key}-mission")

    def milestone_store(self, t, milestone: str) -> Path:
        return self.run_dir(t) / "milestones" / milestone / "sealed"

    def start_mission(self, t) -> None:
        """Record the graph and seal each milestone's scenarios, once (a resumed approval doesn't redo it)."""
        plan = MissionPlan.model_validate(t.flags["mission_plan"])
        now = self.clock()
        for i, m in enumerate(plan.milestones, 1):
            self.con.execute(
                "INSERT OR IGNORE INTO mission_milestones (parent, milestone, ord, title, goal) VALUES (?, ?, ?, ?, ?)",
                (t.key, m.id, i, m.title, m.goal),
            )
        for i, c in enumerate(plan.children, 1):
            self.con.execute(
                "INSERT OR IGNORE INTO mission_children (parent, child_id, ord, title, description, milestone,"
                " depends_on) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (t.key, c.id, i, c.title, c.description, c.milestone, json.dumps(c.depends_on)),
            )
        if t.flags.get("mission_sealed"):
            return
        home = projects.child_repo(self.con, projects.ticket_project(self.con, t.key), "", self.f.spec.repos)
        used = list(
            dict.fromkeys(
                projects.child_repo(self.con, projects.ticket_project(self.con, t.key), c.repo, self.f.spec.repos)
                for c in plan.children
            )
        )
        projects.add_ticket_repos(self.con, t.key, used)  # the parent shows every repo its children change
        if any(r != home for r in used):
            # Sealed scenarios run against one repo's main; a change across repos has no single main to check, so
            # its milestones close when their children land (and the approval note says so).
            for m in plan.milestones:
                self._milestone_sealed(t.key, m.id, {"status": "not-configured"})
            self.set_flags(t, mission_sealed=True)
            return db.event(
                self.con,
                t.key,
                "mission_started",
                now,
                children=len(plan.children),
                milestones=len(plan.milestones),
                repos=used,
            )
        path = self.main_checkout(t)
        profile, _ = load_profile_at(
            path, "HEAD", self.repo_spec(t).profile, sandbox=self.f.spec.runner.kind == "docker"
        )
        if not profile.sealed:
            for m in plan.milestones:
                self._milestone_sealed(t.key, m.id, {"status": "not-configured"})
        else:
            head = _git(path, "rev-parse", "HEAD").strip()
            scenarios, setup = self.qa_scenarios(
                t,
                profile,
                {
                    "ticket": self.ticket_input(t),
                    "mission": plan.summary,
                    # criterion N = milestone N: each scenario checks one milestone's goal end to end on main
                    "milestones": [
                        {
                            "criterion": i,
                            "id": m.id,
                            "title": m.title,
                            "goal": m.goal,
                            "children": [c.title for c in plan.children if c.milestone == m.id],
                        }
                        for i, m in enumerate(plan.milestones, 1)
                    ],
                    "fixtures": self.base_files(t, path, profile.fixtures(), base=head),
                    "sealed_dir": profile.sealed.dir,
                    "run_with": profile.sealed.command,
                },
                len(plan.milestones),
                None,
            )
            run = {"dir": profile.sealed.dir, "command": profile.sealed.command}
            for i, m in enumerate(plan.milestones, 1):
                # A broken setup proves nothing: the same as having no check (enter_mission escalates).
                mine = [s for s in scenarios if s.criterion == i] if setup != "failed" else []
                if not mine:
                    self._milestone_sealed(t.key, m.id, {"status": "none"})
                    continue
                mf = S.seal(self.milestone_store(t, m.id), mine, now, run)
                self._milestone_sealed(
                    t.key, m.id, {"status": "sealed", "digest": mf["digest"], "count": len(mf["files"])}
                )
        self.set_flags(t, mission_sealed=True)
        db.event(self.con, t.key, "mission_started", now, children=len(plan.children), milestones=len(plan.milestones))

    def mission_gaps(self, t) -> tuple[list[str], bool]:
        """(milestones QA wrote no sealed scenario for, whether the repo has sealed scenarios configured at all)."""
        rows = self.con.execute(
            "SELECT milestone, sealed_json FROM mission_milestones WHERE parent = ? ORDER BY ord", (t.key,)
        ).fetchall()
        info = {r["milestone"]: json.loads(r["sealed_json"] or "{}").get("status") for r in rows}
        return [m for m, st in info.items() if st == "none"], all(st != "not-configured" for st in info.values())

    def enter_mission(self, t, by: str):
        """Start the mission only if every milestone has a sealed check (REL-3): a milestone with none would close on
        "no sealed checks to run", so the mission's main safety check would fail open."""
        self.start_mission(t)
        t = self.ticket(t.key)
        missing, configured = self.mission_gaps(t)
        if missing:
            # Forget this attempt's graph and seals, so a revised plan is recorded and sealed afresh on its approval.
            self.con.execute("DELETE FROM mission_milestones WHERE parent = ?", (t.key,))
            self.con.execute("DELETE FROM mission_children WHERE parent = ? AND ticket IS NULL", (t.key,))
            self.set_flags(t, mission_sealed=False, mission_approved_by=None)  # a revised plan needs a new approval
            t = self.ticket(t.key)
            self.post(
                t,
                "mission-unsealed",
                f"Escalated: QA wrote no end-to-end check for milestone(s) {', '.join(missing)}, or none that runs, so "
                "they could close without proof. Revise the mission so each milestone has a goal a "
                "test can check, then resume.",
                mention=True,
            )
            return self.transition(t, "escalated", why=f"no sealed scenarios for {', '.join(missing)}")
        if not configured:
            self.post(
                t,
                "mission-not-sealed",
                "Note: this repo's profile has no `sealed:` section, so milestones close when their children land, "
                "without an end-to-end check on main.",
                mention=False,
            )
        return self.transition(t, "mission", "mission_approved", why=f"/approve-mission by {by}")

    def _milestone_sealed(self, parent: str, milestone: str, info: dict) -> None:
        self.con.execute(
            "UPDATE mission_milestones SET sealed_json = ? WHERE parent = ? AND milestone = ?",
            (json.dumps(info), parent, milestone),
        )

    # ------------------------------------------------------------------ the running mission

    def h_mission(self, t) -> None:
        now = self.clock()
        kids = self.con.execute("SELECT * FROM mission_children WHERE parent = ? ORDER BY ord", (t.key,)).fetchall()
        status = {}
        for c in kids:
            st = c["status"]
            if c["ticket"]:
                row = self.con.execute("SELECT state, flags_json FROM tickets WHERE key = ?", (c["ticket"],)).fetchone()
                state = row["state"] if row else None
                closed = row is not None and bool(json.loads(row["flags_json"] or "{}").get("pr_closed"))
                rolled_back = row is not None and bool(json.loads(row["flags_json"] or "{}").get("rolled_back"))
                closed = closed or rolled_back  # merged, then rolled back on the canary: not landed
                if state in LANDED and st != "landed" and not rolled_back:
                    st = "landed"
                    self.con.execute(
                        "UPDATE mission_children SET status = 'landed', landed_at = ?"
                        " WHERE parent = ? AND child_id = ?",
                        (now, t.key, c["child_id"]),
                    )
                    self.post(
                        t,
                        f"landed:{c['child_id']}",
                        f"{c['child_id']} landed: {c['ticket']} {c['title']}.",
                        mention=False,
                    )
                elif state in STUCK or closed:
                    why = (
                        "its release was rolled back"
                        if rolled_back
                        else "its PR was closed without merging"
                        if closed
                        else f"it is {state}"
                    )
                    self.post(
                        t,
                        f"stuck:{c['child_id']}:{state}:{closed}",
                        f"{c['child_id']} ({c['ticket']}) needs a person: {why}. The mission waits for it.",
                        mention=False,
                    )
            status[c["child_id"]] = st
        ms = self.con.execute("SELECT * FROM mission_milestones WHERE parent = ? ORDER BY ord", (t.key,)).fetchall()
        current = next((m for m in ms if m["status"] != "closed"), None)
        if current is None:
            self.post(t, "mission-done", f"Mission done: all {len(ms)} milestones closed, in order.", mention=False)
            return self.transition(self.ticket(t.key), "done", "mission_complete", why=f"{len(ms)} milestones closed")
        mine = [c for c in kids if c["milestone"] == current["milestone"]]
        for c in mine:
            if status[c["child_id"]] == "waiting" and all(
                status.get(d) == "landed" for d in json.loads(c["depends_on"])
            ):
                self.file_child(t, c)
        if mine and all(status[c["child_id"]] == "landed" for c in mine):
            self.check_milestone(t, current, [m for m in ms if m["status"] == "closed"])
        return None

    def file_child(self, t, c) -> None:
        """File one child in the tracker, assigned to the bot. Idempotent across a crash: the row is marked first,
        and the issue carries a marker a resumed tick finds instead of filing it twice."""
        marker = f"[mission {t.key} · {c['child_id']}]"
        key = None
        if c["status"] == "filing" and hasattr(self.tracker, "all_issues"):
            key = next((i.key for i in self.tracker.all_issues() if marker in (i.description or "")), None)
        if key is None:
            self.con.execute(
                "UPDATE mission_children SET status = 'filing' WHERE parent = ? AND child_id = ?",
                (t.key, c["child_id"]),
            )
            # Only the child's own scope: the parent's text (often what made it oversized) stays on the parent and
            # reaches the child's agents as background (mission_context), not as the ticket to size.
            iface = self._child_plan(t, c["child_id"]).get("interface", "")
            desc = (
                f"{marker}\n{c['description']}"
                + (f"\n\nInterface: {iface}" if iface else "")
                + f"\n\nPart of mission {t.key}; its scope was approved there with /approve-mission."
            )
            issue = self.tracker.create(
                t.key.split("-")[0],
                c["title"],
                desc,
                t.creator,
                t.issue_type or "Story",
                assignee=self.f.spec.tracker.bot,
            )
            key = issue.key
        db.set_control(self.con, f"source:{key}", "mission")
        named = self._child_plan(t, c["child_id"]).get("repo", "")
        if named:
            db.set_control(self.con, f"repo:{key}", named)  # intake puts the child on that repo
        self.con.execute(
            "UPDATE mission_children SET ticket = ?, status = 'filed', filed_at = ? WHERE parent = ? AND child_id = ?",
            (key, self.clock(), t.key, c["child_id"]),
        )
        db.event(self.con, t.key, "mission_child_filed", self.clock(), child=c["child_id"], ticket=key)
        self.post(t, f"filed:{c['child_id']}:{key}", f"Started {c['child_id']} as {key}: {c['title']}.", mention=False)

    @staticmethod
    def _child_plan(t, cid: str) -> dict:
        return next((c for c in t.flags.get("mission_plan", {}).get("children", []) if c["id"] == cid), {})

    def mission_context(self, parent: str, cid: str) -> dict:
        p = self.ticket(parent)
        plan = p.flags.get("mission_plan", {})
        return {
            "parent": parent,
            "parent_title": p.title,
            "summary": plan.get("summary", ""),
            "child": cid,
            "interface": self._child_plan(p, cid).get("interface", ""),
            "siblings": [
                f"{c['id']}{' (' + c['repo'] + ')' if c.get('repo') else ''}: {c['title']}"
                for c in plan.get("children", [])
                if c["id"] != cid
            ],
        }

    def refile_child(self, parent: str, cid: str, by: str = "operator") -> dict:
        return refile(self.con, parent, cid, by, self.clock())

    def check_milestone(self, t, m, closed: list) -> None:
        """All of the milestone's children have landed: run its sealed scenarios (and every closed milestone's again)
        on a fresh checkout of main. Re-checked only when main moves, or when a person asks (`mission recheck`)."""
        path = self.main_checkout(t)
        sha = _git(path, "rev-parse", "HEAD").strip()
        if m["checked_sha"] == sha:
            return
        name = f"{t.key}-mission"
        results, problem = [], ""
        targets = [*closed, m]
        sealed_any = any(json.loads(x["sealed_json"]).get("status") == "sealed" for x in targets)
        if sealed_any:
            profile, _ = load_profile_at(
                path, "HEAD", self.repo_spec(t).profile, sandbox=self.f.spec.runner.kind == "docker"
            )
            self.runner.prepare(name, path)
            try:
                failed = [
                    r for r in V.install(self.runner, name, profile, self.f.spec.runner.timeout_s) if not r.result.ok
                ]
                if failed:
                    problem = f"install failed on main: {failed[0].name}"
                for x in targets if not problem else []:
                    info = json.loads(x["sealed_json"])
                    if info.get("status") != "sealed":
                        continue
                    store = self.milestone_store(t, x["milestone"])
                    manifest, bad = S.check(store, info["digest"])
                    if manifest is None:
                        problem = f"{x['milestone']}: {bad}"
                        break
                    cmd, rel = manifest["run"]["command"], manifest["run"]["dir"]
                    with S.Staged(path, rel, store, manifest):
                        for f in manifest["files"]:
                            one = cmd.replace("{path}", f"{rel}/{f['name']}").replace("{name}", f["name"])
                            r = self.runner.run(name, one.replace("{dir}", rel), self.f.spec.runner.timeout_s)
                            results.append({"milestone": x["milestone"], "name": f["name"], "ok": r.ok})
            finally:
                self.runner.release(name)
        ok = not problem and all(r["ok"] for r in results)
        result = {"sha": sha, "ok": ok, "problem": problem, "results": results}
        now = self.clock()
        if ok:
            self.con.execute(
                "UPDATE mission_milestones SET status = 'closed', closed_at = ?, checked_sha = ?, result_json = ?"
                " WHERE parent = ? AND milestone = ?",
                (now, sha, json.dumps(result), t.key, m["milestone"]),
            )
            db.event(
                self.con, t.key, "milestone_closed", now, milestone=m["milestone"], sha=sha, scenarios=len(results)
            )
            checks = f"{len(results)} sealed checks passed on main" if results else "no sealed checks to run"
            self.post(
                t,
                f"milestone:{m['milestone']}",
                f"Milestone {m['milestone']} closed ({m['title']}): {checks}.",
                mention=False,
            )
            return
        self.con.execute(
            "UPDATE mission_milestones SET status = 'failing', checked_sha = ?, result_json = ? WHERE parent = ?"
            " AND milestone = ?",
            (sha, json.dumps(result), t.key, m["milestone"]),
        )
        failing = sorted({r["milestone"] for r in results if not r["ok"]})
        db.event(
            self.con,
            t.key,
            "milestone_failing",
            now,
            milestone=m["milestone"],
            sha=sha,
            failing=failing,
            problem=problem,
        )
        what = problem or f"sealed checks for {', '.join(failing)} failed on main ({sha[:8]})"
        self.post(
            t,
            f"milestone-failing:{m['milestone']}:{sha[:12]}",
            f"Milestone {m['milestone']} is not closed: {what}. It is re-checked when main changes; a person "
            "can file a fix ticket or run `factory mission recheck`.",
            mention=False,
        )

    def recheck_mission(self, key: str) -> str:
        n = self.con.execute(
            "UPDATE mission_milestones SET checked_sha = NULL WHERE parent = ? AND status != 'closed'", (key,)
        ).rowcount
        db.event(self.con, key, "mission_recheck", self.clock())
        return f"{n} open milestone(s) will be checked again on the next tick"
