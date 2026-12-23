"""What a person can do with the knowledge base: the `kb_...` actions of `service.Operator`, shared by the command line
and the console. Who may do each of them is decided by the caller: the console asks the person's role in the project
(console/knowledge_routes.py), and whoever has the command line on this machine runs the whole factory."""

from __future__ import annotations

from . import confluence, db, projects, rag


class KnowledgeOps:
    """Mixed into service.Operator, which has `f`, `con`, `clock` and `wake`."""

    def kb(self) -> rag.Store:
        spec = self.f.spec
        return rag.Store(
            self.con, rag.make_embedder(spec.rag.embedder, spec.rag.dim), spec.rag, spec.guardrails, self.clock
        )

    def kb_project(self, project: str | None) -> str:
        """The project a person named. Naming none is fine only when there is one to mean: with several, guessing
        would show one project's documents to another."""
        projects.seed_default(self.con, self.f.spec)  # a factory used from the command line first has none yet
        ids = [r["id"] for r in self.con.execute("SELECT id FROM projects ORDER BY id")]
        if project:
            if project not in ids:
                raise ValueError(f"there is no project '{project}'; choose from: {', '.join(ids) or 'none yet'}")
            return project
        if len(ids) != 1:
            raise ValueError(f"say which project: {', '.join(ids)}" if ids else "make a project first")
        return ids[0]

    def kb_add(
        self, name: str, data: bytes, by: str = "operator", project: str | None = None, shared: bool = False
    ) -> dict:
        try:
            doc = self.kb().add(name, data, project=self.kb_project(project), uploaded_by=by, shared=shared)
        except ValueError as e:  # a file that can't be read, no such project, or no local model
            return {"ok": False, "error": str(e)}
        if not doc["duplicate"]:
            self._kb_event("kb_added", doc, by, chunks=doc["chunks"], masked=doc["masked"])
        return {"ok": True, **doc}

    def _kb_event(self, kind: str, doc: dict, by: str, **more) -> None:
        about = {"doc": doc["id"], "name": doc["name"], "project": doc["project"], "shared": doc["shared"]}
        db.event(self.con, None, kind, self.clock(), by=by, **about, **more)

    def kb_list(self, project=None) -> dict:
        """What one project is served; `rag.EVERYTHING` for the person who looks after the whole factory."""
        scope = project if project is rag.EVERYTHING else self.kb_project(project)
        store = self.kb()
        return {
            "enabled": self.f.spec.rag.enabled,
            "embedder": store.embedder.id,
            "stale": store.stale(scope),
            "chunks": store.count(scope),
            "supported": rag.SUPPORTED,
            "max_mb": rag.MAX_BYTES / 1e6,
            "docs": store.docs(scope),
        }

    def kb_remove(self, doc: int, by: str = "operator") -> dict:
        store = self.kb()
        try:
            d = store.get(doc)
        except KeyError:
            return {"ok": False, "error": f"no document {doc}"}
        if d["source"] != "upload":  # the next sync would bring it straight back
            return {"ok": False, "error": "this page comes from Confluence: delete or restrict it there"}
        store.remove(doc)
        self._kb_event("kb_removed", d, by)
        return {"ok": True}

    def kb_assign(
        self, doc: int, project: str | None = None, shared: bool | None = None, by: str = "operator"
    ) -> dict:
        """Say whose an unassigned document is, or give one to every project (and take that back)."""
        try:
            d = self.kb().assign(doc, project=self.kb_project(project) if project else None, shared=shared)
        except KeyError:
            return {"ok": False, "error": f"no document {doc}"}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        self._kb_event("kb_assigned", d, by)
        return {"ok": True, **d}

    def kb_search(self, query: str, k: int | None = None, project: str | None = None) -> dict:
        hits = self.kb().search(query, project=self.kb_project(project), k=k)
        return {"hits": [{**h.as_input(), "doc": h.doc} for h in hits]}

    def kb_reindex(self, project=None, by: str = "operator") -> dict:
        scope = project if project is rag.EVERYTHING else self.kb_project(project)
        n = self.kb().reindex(scope)
        name = None if scope is rag.EVERYTHING else scope
        db.event(self.con, None, "kb_reindexed", self.clock(), by=by, project=name, chunks=n)
        return {"ok": True, "chunks": n}

    # ---- Confluence: one space per project

    def kb_space(self, project: str | None = None) -> dict:
        return confluence.view(self.f, self.con, self.kb_project(project), self.clock())

    def kb_link(self, space: str | None, project: str | None = None, by: str = "operator") -> dict:
        """Give a project its space, or take it away (None). Takes effect at the next sync."""
        pid = self.kb_project(project)
        try:
            confluence.link(self.con, pid, space, by)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        db.event(self.con, None, "kb_space_linked", self.clock(), by=by, project=pid, space=space or None)
        return {"ok": True, **self.kb_space(pid)}

    def kb_sync(self, project: str | None = None) -> dict:
        """Sync now, and wait for it (the command line, and the process the line starts)."""
        return confluence.sync(self.f, self.con, self.kb(), self.kb_project(project))

    def kb_sync_start(self, project: str | None = None) -> dict:
        """Sync now, in its own process (the console). It works while the line is paused or no runner is on."""
        pid = self.kb_project(project)
        v = self.kb_space(pid)
        for wrong, why in (
            (v["space"] is None, "this project has no Confluence space"),
            (not v["connected"], "Confluence is not connected: an admin does that in Settings > Integrations"),
            (v.get("status") == "running", "a sync is already running"),
        ):
            if wrong:
                return {"ok": False, "error": why}
        confluence.start_sync(self.f, pid)
        return {"ok": True, **v}
