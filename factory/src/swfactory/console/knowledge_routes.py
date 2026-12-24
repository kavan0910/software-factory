"""The Knowledge page's API. Documents are project data, so what a person may do follows their role in the project:

  viewer    lists and searches the project's documents (and the shared ones)
  manager   also adds and removes them, re-embeds them and asks for a Confluence sync
  admin     also says whose an unassigned document is, shares one with every project, and links a Confluence space

Linking is the admin's because the factory reads Confluence with one account: a project manager who could name any
space could read another team's. A document someone may not see answers 404, exactly like one that does not exist."""

from __future__ import annotations

import base64
import binascii

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
from swf_knowledge import documents

from .. import projects


class UploadBody(BaseModel):
    name: str
    content_b64: str  # the file's bytes, base64: JSON keeps the write path the same as every other console action
    project: str = ""
    shared: bool = False


class SearchBody(BaseModel):
    query: str = ""
    project: str = ""


class ReindexBody(BaseModel):
    project: str = ""


class AssignBody(BaseModel):
    project: str | None = None
    shared: bool | None = None


class SpaceBody(BaseModel):
    space: str = ""  # empty: take it away


def register(app: FastAPI, *, con, ops) -> None:
    def who(request: Request) -> str:
        user = getattr(request.state, "user", None)
        return user["email"] if user else "console"

    def mine(request: Request) -> list[dict]:
        access = request.state.access
        rows = con.execute("SELECT id, name FROM projects ORDER BY name COLLATE NOCASE")
        return [
            {"id": p["id"], "name": p["name"], "role": access.role(p["id"])}
            for p in rows
            if access.allows(p["id"], "viewer")
        ]

    def project_for(request: Request, named: str, need: str) -> str:
        """The project a request is about. Naming none works for someone who is in just one."""
        access = request.state.access
        if not named:
            ids = [p["id"] for p in mine(request)]
            if len(ids) != 1:
                raise HTTPException(400, "choose a project")
            named = ids[0]
        try:
            projects.require_project(con, access, named, need)
        except projects.ProjectError as e:
            raise HTTPException(e.status, str(e)) from None
        return named

    def admin(request: Request) -> bool:
        return request.state.access.everything

    def act(fn, *a, refused: int = 400, **kw):
        try:
            r = fn(*a, **kw)
        except ValueError as e:  # the local model is missing, say: the message tells what to do
            raise HTTPException(409, str(e)) from None
        if not r.get("ok", True):
            raise HTTPException(refused, r["error"])
        return r

    def shown(request: Request, d: dict, project: str) -> dict:
        """A shared document from another project says that it is shared, not whose it is or who added it."""
        if admin(request) or d["project"] == project:
            return d
        return {**d, "project": None, "uploaded_by": ""}

    @app.get("/api/knowledge")
    def knowledge(request: Request, project: str = ""):
        choices = mine(request)
        if not project:  # the page opens on the first of the person's projects
            project = choices[0]["id"] if choices else ""
        more = {"projects": choices, "project": project or None}
        more["unassigned"] = ops.kb().unassigned() if admin(request) else []
        if not project:
            return {**more, "enabled": ops.f.spec.rag.enabled, "embedder": ops.kb().embedder.id, "stale": False,
                    "chunks": 0, "supported": documents.SUPPORTED, "max_mb": documents.MAX_BYTES / 1e6, "docs": [],
                    "confluence": None, "can": {"manage": False, "admin": admin(request)}}  # fmt: skip
        project = project_for(request, project, "viewer")
        out = ops.kb_list(project)
        out["docs"] = [shown(request, d, project) for d in out["docs"]]
        can = {"manage": request.state.access.allows(project, "manager"), "admin": admin(request)}
        return {**out, **more, "can": can, "confluence": ops.kb_space(project)}

    @app.post("/api/knowledge")
    def knowledge_add(body: UploadBody, request: Request):
        project = project_for(request, body.project, "manager")
        if body.shared and not admin(request):
            raise HTTPException(403, "only an admin can share a document with every project")
        if len(body.content_b64) > documents.MAX_BYTES * 4 // 3 + 16:
            raise HTTPException(413, f"the limit is {documents.MAX_BYTES / 1e6:.0f} MB")
        try:
            data = base64.b64decode(body.content_b64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise HTTPException(400, "content_b64 is not valid base64") from e
        return act(ops.kb_add, body.name, data, by=who(request), project=project, shared=body.shared)

    @app.delete("/api/knowledge/{doc}")
    def knowledge_remove(doc: int, request: Request):
        missing = HTTPException(404, f"no document {doc}")
        try:
            d = ops.kb().get(doc)
        except KeyError:
            raise missing from None
        access = request.state.access
        if not admin(request):
            if not (access.allows(d["project"], "viewer") or (d["shared"] and access.project_ids)):
                raise missing
            if d["shared"]:
                raise HTTPException(403, "every project uses this document: only an admin can remove it")
            if not access.allows(d["project"], "manager"):
                raise HTTPException(403, "your role in this project cannot do that")
        return act(ops.kb_remove, doc, by=who(request), refused=409)

    @app.patch("/api/knowledge/{doc}")  # admins only (policy.py)
    def knowledge_assign(doc: int, body: AssignBody, request: Request):
        try:
            ops.kb().get(doc)
        except KeyError:
            raise HTTPException(404, f"no document {doc}") from None
        return act(ops.kb_assign, doc, project=body.project, shared=body.shared, by=who(request))

    @app.post("/api/knowledge/search")
    def knowledge_search(body: SearchBody, request: Request):
        return act(ops.kb_search, body.query, project=project_for(request, body.project, "viewer"))

    @app.post("/api/knowledge/reindex")
    def knowledge_reindex(request: Request, body: ReindexBody | None = None):
        named = body.project if body else ""
        if not named and admin(request):
            return act(ops.kb_reindex, documents.EVERYTHING, by=who(request))
        return act(ops.kb_reindex, project_for(request, named, "manager"), by=who(request))

    @app.put("/api/projects/{id}/confluence")  # admins only (policy.py): see the top of this file
    def link_space(id: str, body: SpaceBody, request: Request):
        r = act(ops.kb_link, body.space.strip() or None, project=id, by=who(request), refused=400)
        if r["space"] and r["connected"]:
            ops.kb_sync_start(id)
        return ops.kb_space(id)

    @app.post("/api/projects/{id}/confluence/sync")
    def sync_space(id: str):
        return act(ops.kb_sync_start, id, refused=409)
