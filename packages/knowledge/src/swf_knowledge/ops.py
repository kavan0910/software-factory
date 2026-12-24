"""What a person can do with the knowledge base: the `kb_...` actions, shared by our command line, a factory's, and its
console. Who may do each of them is for the caller to decide: a console asks the person's role in the project, and
whoever has the command line on this machine may do all of it."""

from __future__ import annotations

from swf_base.sqlite import event

from . import confluence, documents
from .part import Knowledge


class KnowledgeOps:
    """`knowledge` is the part. The rest has a plain default that a factory replaces with its own."""

    knowledge: Knowledge

    def note(self, kind: str, **detail) -> None:
        event(self.knowledge.con, None, kind, self.knowledge.clock(), **detail)

    def start_sync(self, project: str) -> None:
        if self.knowledge.start_sync:
            self.knowledge.start_sync(project)

    def kb(self) -> documents.Store:
        return self.knowledge.documents()

    def kb_project(self, project: str | None) -> str:
        """The project a person named. Naming none is fine only when there is one to mean: with several, guessing
        would show one project's documents to another."""
        ids = [r["id"] for r in self.knowledge.con.execute("SELECT id FROM projects ORDER BY id")]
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
        self.note(kind, by=by, **about, **more)

    def kb_list(self, project=None) -> dict:
        """What one project is served; `documents.EVERYTHING` for the person who looks after the whole factory."""
        scope = project if project is documents.EVERYTHING else self.kb_project(project)
        store = self.kb()
        return {
            "enabled": self.knowledge.settings.rag.enabled,
            "embedder": store.embedder.id,
            "stale": store.stale(scope),
            "chunks": store.count(scope),
            "supported": documents.SUPPORTED,
            "max_mb": documents.MAX_BYTES / 1e6,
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
        scope = project if project is documents.EVERYTHING else self.kb_project(project)
        n = self.kb().reindex(scope)
        name = None if scope is documents.EVERYTHING else scope
        self.note("kb_reindexed", by=by, project=name, chunks=n)
        return {"ok": True, "chunks": n}

    # ---- Confluence: one space per project

    def kb_space(self, project: str | None = None) -> dict:
        return self.knowledge.space(self.kb_project(project))

    def kb_link(self, space: str | None, project: str | None = None, by: str = "operator") -> dict:
        """Give a project its space, or take it away (None). Takes effect at the next sync."""
        pid = self.kb_project(project)
        try:
            confluence.link(self.knowledge.con, pid, space, by)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        self.note("kb_space_linked", by=by, project=pid, space=space or None)
        return {"ok": True, **self.kb_space(pid)}

    def kb_sync(self, project: str | None = None) -> dict:
        """Sync now, and wait for it (the command line, and the process the line starts)."""
        return self.knowledge.sync(self.kb_project(project))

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
        self.start_sync(pid)
        return {"ok": True, **v}
