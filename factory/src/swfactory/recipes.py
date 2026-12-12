"""Automation recipes: the chore lane (Phase 11, R6.6).

A recipe (automations/<name>.yaml) runs on its schedule inside the runner's tick.

- change: its commands run first in a scratch checkout of main. Only if they change something (inside the recipe's
  `paths`) is a chore ticket filed. That ticket runs the line with no questions, a spec and plan pre-approved by the
  chore lane, and the recipe's own budget; at implement the recipe's commands (not the Dev) make the change in the
  ticket's sandbox, then verify, report and the PR run as usual, and a person reviews and merges. An `agent` recipe
  has the Dev make the change from the recipe's prompt instead.
- check: its commands run on a fresh checkout of main; a failure files a ticket with their output (once while open).

A recipe whose PRs are closed without merging `retire_after_closed` times in a row is retired (it stops running
until a person re-enables it).
"""

from __future__ import annotations

import fnmatch
import json

from . import db
from .config import RecipeSpec
from .workspace import _git


def in_paths(rel: str, globs: list[str]) -> bool:
    return not globs or any(fnmatch.fnmatch(rel, g) for g in globs)


def revert_outside(path, globs: list[str]) -> list[str]:
    """Undo any change a recipe made outside its paths; returns the files kept."""
    _git(path, "add", "-A")
    changed = [f for f in _git(path, "diff", "--cached", "--name-only").splitlines() if f]
    outside = [f for f in changed if not in_paths(f, globs)]
    if outside:
        _git(path, "reset", "-q", "--", *outside)
        _git(
            path,
            "checkout",
            "--",
            *[f for f in outside if _git(path, "cat-file", "-t", f"HEAD:{f}", check=False).strip() == "blob"],
            check=False,
        )
        _git(path, "clean", "-fdq", "--", *outside, check=False)
        _git(path, "add", "-A")
    return [f for f in changed if in_paths(f, globs)]


def status(f, con) -> list[dict]:
    out = []
    for name, rc in f.recipes.items():
        row = con.execute("SELECT * FROM recipes WHERE name = ?", (name,)).fetchone()
        runs = [
            dict(r)
            for r in con.execute(
                "SELECT at, outcome, ticket, detail, settled FROM recipe_runs WHERE recipe = ?"
                " ORDER BY id DESC LIMIT 10",
                (name,),
            )
        ]
        out.append(
            {
                "name": name,
                "title": rc.title,
                "kind": rc.kind,
                "agent": rc.agent,
                "every_h": rc.every_h,
                "enabled": rc.enabled,
                "status": (row["status"] if row else "never run") if rc.enabled else "disabled",
                "retired_reason": row["retired_reason"] if row else None,
                "last_run_at": row["last_run_at"] if row else None,
                "runs": runs,
            }
        )
    return out


SCRIPTS = ".factory-recipes"


def with_scripts(f, path, commands: list[str]) -> list[str]:
    """`{scripts}` = the factory's automations/scripts, copied into the checkout (so it runs inside the sandbox)."""
    import shutil

    if not any("{scripts}" in c for c in commands):
        return commands
    src = f.root / f.spec.automations_dir / "scripts"
    dst = path / SCRIPTS
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    exclude = path / ".git" / "info" / "exclude" if (path / ".git").is_dir() else None
    if exclude is None:
        exclude = path / _git(path, "rev-parse", "--git-path", "info/exclude").strip()
    exclude.parent.mkdir(parents=True, exist_ok=True)
    if SCRIPTS not in (exclude.read_text() if exclude.exists() else ""):
        with exclude.open("a") as fh:
            fh.write(f"\n{SCRIPTS}/\n")
    return [c.replace("{scripts}", SCRIPTS) for c in commands]


class RecipeHandlers:
    """Mixed into the Orchestrator (needs: f, con, clock, tracker, workspace, runner, notify)."""

    def recipes_tick(self) -> list[str]:
        ran, now = [], self.clock()
        for name, rc in self.f.recipes.items():
            if not rc.enabled:
                continue
            row = self._recipe_row(name)
            self.settle_recipe(rc)
            row = self._recipe_row(name)
            if row["status"] != "active":
                continue
            if row["last_run_at"] is not None and now - row["last_run_at"] < rc.every_h * 3600:
                continue
            try:
                self.run_recipe(name)
            except Exception as e:  # recorded; the next scheduled run tries again
                self._recipe_run(name, "error", detail=f"{type(e).__name__}: {e}"[:1500])
            ran.append(name)
        return ran

    def _recipe_row(self, name: str):
        self.con.execute("INSERT OR IGNORE INTO recipes (name) VALUES (?)", (name,))
        return self.con.execute("SELECT * FROM recipes WHERE name = ?", (name,)).fetchone()

    def _recipe_run(self, name: str, outcome: str, ticket: str | None = None, detail: str = "") -> None:
        now = self.clock()
        self.con.execute(
            "INSERT INTO recipe_runs (recipe, at, outcome, ticket, detail) VALUES (?, ?, ?, ?, ?)",
            (name, now, outcome, ticket, detail),
        )
        self.con.execute("UPDATE recipes SET last_run_at = ?, runs = runs + 1 WHERE name = ?", (now, name))
        db.event(self.con, ticket, "recipe_run", now, recipe=name, outcome=outcome)

    def _open_ticket(self, name: str) -> str | None:
        for r in self.con.execute(
            "SELECT rr.ticket, t.state, t.flags_json FROM recipe_runs rr LEFT JOIN tickets t ON t.key = rr.ticket"
            " WHERE rr.recipe = ? AND rr.ticket IS NOT NULL AND rr.settled IS NULL",
            (name,),
        ):
            if r["state"] not in ("done", "rejected"):
                return r["ticket"]
        return None

    def run_recipe(self, name: str) -> dict:
        rc: RecipeSpec = self.f.recipes[name]
        self._recipe_row(name)
        open_t = self._open_ticket(name)
        if open_t:
            self._recipe_run(name, "skipped", detail=f"{open_t} is still open")
            return {"recipe": name, "outcome": "skipped", "open": open_t}
        repo = self.f.spec.repos[rc.repo]
        key = f"recipe-{name}"
        path = self.workspace.base_checkout(repo.url, repo.default_branch, name=key)
        _git(path, "checkout", "--quiet", "--", ".")
        _git(path, "clean", "-fdq", check=False)
        cmds = with_scripts(self.f, path, rc.run)
        if rc.kind == "check":
            self.runner.prepare(key, path)
            try:
                outs = [self.runner.run(key, cmd, self.f.spec.runner.timeout_s) for cmd in cmds]
            finally:
                self.runner.release(key)
            failed = [(cmd, r) for cmd, r in zip(rc.run, outs, strict=True) if not r.ok]
            if not failed:
                self._recipe_run(name, "check-passed")
                return {"recipe": name, "outcome": "check-passed"}
            body = "\n\n".join(f"$ {cmd}\n{r.tail(40)}" for cmd, r in failed)
            issue = self._file_chore(rc, f"[{rc.name}] {rc.title}", f"{rc.desc}\n\nThe check failed on main:\n\n{body}")
            self._recipe_run(name, "check-failed", issue, detail=body[-1500:])
            return {"recipe": name, "outcome": "check-failed", "ticket": issue}
        changed: list[str] = []
        if not rc.agent:  # a dry run on main: file a chore only if the commands change something
            self.runner.prepare(key, path)
            try:
                outs = [self.runner.run(key, cmd, self.f.spec.runner.timeout_s) for cmd in cmds]
            finally:
                self.runner.release(key)
            bad = [(c, r) for c, r in zip(rc.run, outs, strict=True) if not r.ok]
            if bad:
                detail = f"$ {bad[0][0]}\n{bad[0][1].tail(30)}"
                self._recipe_run(name, "error", detail=detail)
                return {"recipe": name, "outcome": "error", "detail": detail}
            changed = revert_outside(path, rc.paths)
            _git(path, "reset", "-q")
            _git(path, "checkout", "--quiet", "--", ".")
            _git(path, "clean", "-fdq", check=False)
            if not changed:
                self._recipe_run(name, "nothing")
                return {"recipe": name, "outcome": "nothing"}
        desc = (
            f"{rc.desc}\n\nThis chore was filed by the {rc.name} recipe"
            + (f"; a dry run on main changed: {', '.join(changed)}" if changed else "")
            + "."
        )
        issue = self._file_chore(rc, f"[chore] {rc.title}", desc)
        self._recipe_run(name, "filed", issue, detail=", ".join(changed))
        return {"recipe": name, "outcome": "filed", "ticket": issue, "changed": changed}

    def _file_chore(self, rc: RecipeSpec, title: str, desc: str) -> str:
        project = self.f.spec.tracker.projects[0]
        issue = self.tracker.create(
            project, title[:120], desc, "factory-chores", rc.issue_type, assignee=self.f.spec.tracker.bot
        )
        db.set_control(self.con, f"source:{issue.key}", f"recipe:{rc.name}")
        return issue.key

    def settle_recipe(self, rc: RecipeSpec) -> None:
        """Merged or closed, for this recipe's chores; retire it after too many closed PRs in a row."""
        for r in self.con.execute(
            "SELECT rr.id, rr.ticket, t.state, t.flags_json FROM recipe_runs rr JOIN tickets t ON t.key = rr.ticket"
            " WHERE rr.recipe = ? AND rr.settled IS NULL",
            (rc.name,),
        ).fetchall():
            flags = json.loads(r["flags_json"] or "{}")
            settled = (
                "merged"
                if flags.get("merged_at")
                else "closed"
                if flags.get("pr_closed") or r["state"] == "rejected"
                else None
            )
            if settled:
                self.con.execute("UPDATE recipe_runs SET settled = ? WHERE id = ?", (settled, r["id"]))
        streak = 0
        for r in self.con.execute(
            "SELECT settled FROM recipe_runs WHERE recipe = ? AND settled IS NOT NULL ORDER BY id DESC", (rc.name,)
        ):
            if r["settled"] != "closed":
                break
            streak += 1
        self.con.execute("UPDATE recipes SET closed_streak = ? WHERE name = ?", (streak, rc.name))
        if streak >= rc.retire_after_closed:
            why = f"{streak} of its PRs in a row were closed without merging"
            cur = self.con.execute(
                "UPDATE recipes SET status = 'retired', retired_reason = ? WHERE name = ? AND status = 'active'",
                (why, rc.name),
            )
            if cur.rowcount:
                db.event(self.con, None, "recipe_retired", self.clock(), recipe=rc.name, reason=why)
                if self.notify:
                    self.notify(f"Factory: recipe {rc.name} retired", why)

    def recipe_change(self, t, path, rc: RecipeSpec) -> list[str]:
        """The chore's change at implement: the recipe's commands in the ticket's sandbox, kept to its paths."""
        for cmd in with_scripts(self.f, path, rc.run):
            r = self.runner.run(t.key, cmd, self.f.spec.runner.timeout_s)
            if not r.ok:
                raise RuntimeError(f"recipe command failed: {cmd}: {r.tail(20)}")
        kept = revert_outside(path, rc.paths)
        _git(path, "reset", "-q")
        return kept
