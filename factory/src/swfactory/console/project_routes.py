"""Projects, who is in them, and which repos each uses. Access is decided in policy.py (ROUTES); this file only applies
the finer points the URL alone cannot say (a project manager may rename a project but not re-key it)."""

from __future__ import annotations

import threading
import time

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from .. import db, projects, readiness
from ..config import Factory


class NewProject(BaseModel):
    name: str
    tracker_keys: list[str] | str
    description: str = ""
    repos: list[str] = []


class EditProject(BaseModel):
    name: str | None = None
    description: str | None = None
    tracker_keys: list[str] | str | None = None


class RepoList(BaseModel):
    repos: list[str]


class NewMember(BaseModel):
    email: str
    role: str


class RoleBody(BaseModel):
    role: str


class NewRepo(BaseModel):
    name: str
    url: str
    default_branch: str = "main"


def register(app: FastAPI, *, con, f: Factory, wake=lambda: None) -> None:
    def fail(e: projects.ProjectError):
        raise HTTPException(e.status, str(e)) from None

    def audit(request: Request, kind: str, **detail):
        user = getattr(request.state, "user", None)
        db.event(con, None, kind, time.time(), by=(user or {}).get("email", "local"), **detail)

    def terminal() -> set[str]:
        return {n for n, s in f.blueprint.states.items() if s.terminal}

    def view(request: Request, pid: str) -> dict:
        access = request.state.access
        p = projects.get_project(con, pid, members=True)
        p["role"] = access.role(pid)
        if not access.allows(pid, "manager"):  # colleagues' names and roles, not their email addresses
            p["members"] = [{k: v for k, v in m.items() if k != "email"} for m in p["members"]]
        return p

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects")
    def list_projects(request: Request):
        return projects.list_projects(con, request.state.access)

    @app.post("/api/projects")
    def create_project(body: NewProject, request: Request):
        try:
            p = projects.create_project(
                con, body.name, body.tracker_keys, body.description, body.repos, known_repos=set(f.spec.repos)
            )
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_created", project=p["id"], repos=p["repos"])
        wake()  # the runner starts looking for the new tracker key
        return view(request, p["id"])

    @app.get("/api/projects/{id}")
    def get_project(id: str, request: Request):
        try:
            return view(request, id)
        except projects.ProjectError as e:
            fail(e)

    @app.patch("/api/projects/{id}")
    def edit_project(id: str, body: EditProject, request: Request):
        if body.tracker_keys is not None and not request.state.access.everything:
            raise HTTPException(403, "only an admin can change a project's tracker keys")
        try:
            projects.update_project(
                con, id, name=body.name, description=body.description, tracker_keys=body.tracker_keys
            )
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_edited", project=id)
        wake()
        return view(request, id)

    @app.delete("/api/projects/{id}")
    def delete_project(id: str, request: Request):
        try:
            projects.delete_project(con, id)
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_deleted", project=id)
        return {"ok": True}

    @app.put("/api/projects/{id}/repos")
    def set_repos(id: str, body: RepoList, request: Request):
        try:
            projects.set_repos(
                con,
                id,
                body.repos,
                known_repos=set(f.spec.repos),
                open_repos_of=projects.unfinished_repos(con, id, terminal()),
            )
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_repos_set", project=id, repos=body.repos)
        return view(request, id)

    # ------------------------------------------------------------------ are its repos ready?

    checking = threading.Lock()  # one check at a time: each fetches from the git host

    @app.get("/api/projects/{id}/readiness")
    def readiness_last(id: str):
        """The last check of each repo in the project, or null for one never checked. Reads nothing from the host."""
        return [{"repo": r, "result": readiness.last(con, r)} for r in projects.project_repo_names(con, id)]

    @app.post("/api/projects/{id}/readiness")
    def readiness_check(id: str, request: Request):
        projects.apply_repos(f, con)
        repos = [r for r in projects.project_repo_names(con, id) if r in f.spec.repos]
        if not checking.acquire(blocking=False):
            raise HTTPException(409, "a check is already running: try again in a moment")
        try:
            out = [{"repo": r, "result": readiness.run(f, con, r)} for r in repos]
        finally:
            checking.release()
        audit(request, "repos_checked", project=id, repos=repos)
        return out

    # ------------------------------------------------------------------ members

    @app.post("/api/projects/{id}/members")
    def add_member(id: str, body: NewMember, request: Request):
        try:
            projects.add_member(con, id, body.email, body.role)
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_member_added", project=id, member=body.email.strip().lower(), role=body.role)
        return view(request, id)

    @app.patch("/api/projects/{id}/members/{user_id}")
    def change_member(id: str, user_id: str, body: RoleBody, request: Request):
        try:
            projects.set_member_role(con, id, user_id, body.role)
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_member_role", project=id, user=user_id, role=body.role)
        return view(request, id)

    @app.delete("/api/projects/{id}/members/{user_id}")
    def remove_member(id: str, user_id: str, request: Request):
        try:
            projects.remove_member(con, id, user_id)
        except projects.ProjectError as e:
            fail(e)
        audit(request, "project_member_removed", project=id, user=user_id)
        return view(request, id)

    # ------------------------------------------------------------------ repos

    @app.get("/api/repos")
    def list_repos():
        return projects.describe_repos(con, f.spec.repos)

    @app.post("/api/repos")
    def add_repo(body: NewRepo, request: Request):
        try:
            r = projects.add_repo(con, f.spec.repos, body.name, body.url, body.default_branch)
        except projects.ProjectError as e:
            fail(e)
        projects.apply_repos(f, con)
        audit(request, "repo_added", repo=r["name"], url=r["url"])
        return r

    @app.delete("/api/repos/{name}")
    def delete_repo(name: str, request: Request):
        try:
            projects.delete_repo(con, name)
        except projects.ProjectError as e:
            fail(e)
        f.spec.repos.pop(name, None)
        audit(request, "repo_removed", repo=name)
        return {"ok": True}
