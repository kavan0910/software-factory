"""All of this package as one object: what a factory asks for (swf_records.parts.Knowledge), and what the command line,
the MCP server and a console use to look after it."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from swf_base.sqlite import event
from swf_records import Change, Check, Plan
from swf_records.parts import Agreed, Checkout, Contract, Project, Questions, Repo, Subject, Verdict

from . import brief, confluence, decisions, documents, impact, system_map, tables
from .settings import Settings

MAX_DECISIONS = 12


class Knowledge:
    def __init__(
        self,
        con,
        settings: Settings | None = None,
        *,
        stores: Path,
        clock: Callable[[], float] = time.time,
        wiki: Callable[[], confluence.Confluence | None] = lambda: None,
        connected: Callable[[], bool] = lambda: False,
        start_sync: Callable[[str], object] | None = None,
    ):
        """`con` is a database made by `tables`. `settings` is ours, or anything with the same names. `stores` is a
        folder for the bare clones the map is read from. `wiki` signs in to Confluence, and raises when it can't.
        `start_sync` starts `sync(project)` in a process of its own, for `tick`."""
        self.con, self.settings, self.stores, self.clock = con, settings or Settings(), Path(stores), clock
        self.wiki, self.connected, self.start_sync = wiki, connected, start_sync
        self._syncing = None

    # ---- what a factory asks

    def know(self, read: Callable[[], tuple[Iterable[Project], Iterable[Repo]]]) -> None:
        tables.know(self.con, read)

    def passages(self, about: Subject) -> list[dict]:
        out, used = [], 0
        for h in self.documents(masked=False).search(about.text, project=about.project):
            if used + len(h.text) > self.settings.rag.max_chars and out:
                break
            out.append(h.as_input())
            used += len(h.text)
        return out

    def context(self, about: Subject, want: set[str]) -> dict:
        out: dict = {}
        if "decisions" in want:
            mine = decisions.matching(self.con, about.project, about.repo, None, self.clock())
            mine.sort(key=lambda d: not d["temporary"])
            if mine:
                out["decisions"] = [decisions.as_input(d) for d in mine[:MAX_DECISIONS]]
            if len(mine) > MAX_DECISIONS:
                out["decisions_left_out"] = len(mine) - MAX_DECISIONS
        spec = self.settings.system_map
        if spec.enabled and "map" in want:
            row = self.con.execute("SELECT files_json FROM map_repos WHERE repo = ?", (about.repo,)).fetchone()
            files = json.loads(row["files_json"]) if row and "files" in want else None
            scope = self.scope(about.project, about.repo)
            found = brief.map_input(scope, about.repo, about.text, spec.max_chars, files)
            if found:
                out["system_map"] = found
        return out

    def questions(self, plan: Plan, project: str | None) -> Questions:
        asked = decisions.questions(self.con, project, plan.repo, plan, self.clock())
        said, told = impact.declared_breaks(self.con, project, plan)
        return Questions([*asked, *said], told)

    def callers(
        self, change: Change, project: str | None, at: Checkout, agreed: Agreed, contract: Contract
    ) -> Verdict | None:
        if not self.settings.system_map.enabled:
            return None
        return impact.check(self.con, change, project, at, agreed, contract, self.stores)

    def designs(self, change: Change, project: str | None, agreed: Agreed) -> Verdict | None:
        """Whoever wrote the change may have changed files the plan did not name, and so a temporary design nobody was
        asked about."""
        files = change.files
        found = decisions.matching(self.con, project, change.repo, files, self.clock()) if files else []
        missed = [d for d in found if d["temporary"] and decisions.label(d) not in agreed.asked]
        if not missed:
            return None
        hold = " ".join(
            f"The change touches files under {decisions.label(d)}, which is temporary, and the approved plan did not"
            f" ask about it. The goal: {d['target'].rstrip('.')}. Keep this change, or refactor to the goal first?"
            for d in missed
        )
        said = "a person has to decide about a temporary design"
        return Verdict(Check(name="project decisions", status="warn", detail=said), hold=hold)

    def tick(self) -> None:
        self.sync_due()
        self.read_repos()

    # ---- looking after it

    def documents(self, masked: bool = True) -> documents.Store:
        s = self.settings
        embedder = documents.make_embedder(s.rag.embedder, s.rag.dim)
        return documents.Store(self.con, embedder, s.rag, s.guardrails if masked else None, self.clock)

    def scope(self, project: str | None, own: str | None = None) -> system_map.Scope:
        return system_map.Scope(self.con, project, own)

    def read_repos(self) -> None:
        """Look at the branches nobody looked at for a while, and read the ones that moved."""
        spec = self.settings.system_map
        if spec.enabled:
            system_map.tick(self.con, self.stores, self.clock, spec.every_min * 60)

    def refresh(self, repos: Iterable[str]) -> None:
        """Read these repos now, and wait for it."""
        for name in repos:
            r = self.con.execute("SELECT url, branch FROM repos WHERE name = ?", (name,)).fetchone()
            if r:
                system_map.refresh(self.con, name, r["url"], r["branch"], self.stores, self.clock())

    def space(self, project: str) -> dict:
        every = self.settings.confluence.sync_every_h
        return confluence.view(self.con, project, self.clock(), connected=self.connected(), every_h=every)

    def sync(self, project: str, client: confluence.Confluence | None = None) -> dict:
        """Bring a project's wiki pages up to date, and wait for it."""

        def connect():
            found = client or self.wiki()
            if found is None:
                raise confluence.ConfluenceError("Confluence is not connected")
            return found

        return confluence.sync(self.con, self.documents(), project, connect, self.settings.confluence)

    def sync_due(self) -> str | None:
        """Start the sync that is due, one at a time. Returns its project."""
        now, s = self.clock(), self.settings
        try:
            if self._syncing is not None and self._syncing.poll() is None:
                return None
            if self.start_sync is None or not s.rag.enabled or not s.confluence.sync_every_h or not self.connected():
                return None
            project = confluence.claim_due(self.con, now)
            if project:
                self._syncing = self.start_sync(project)
            return project
        except Exception as e:  # noqa: BLE001 - upkeep: recorded, and nobody waits for it
            event(self.con, None, "kb_sync_error", now, error=f"{type(e).__name__}: {e}"[:300])
            return None
