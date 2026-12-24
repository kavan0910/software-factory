"""The System page: a project's map and its decisions. Who may do what is in policy.py: anyone in the project reads,
operators propose, and only a project manager or an admin makes a decision active or ends one."""

from __future__ import annotations

import time

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from swf_knowledge import decisions, system_map

from .. import knowledge_part, projects
from ..config import Factory


class NewDecision(BaseModel):
    title: str = Field(max_length=300)
    context: str = Field(max_length=4000)
    repo: str = ""
    temporary: bool = False
    target: str = Field("", max_length=4000)
    review_by: str = ""
    review_when: str = Field("", max_length=1000)
    paths: list[str] = Field([], max_length=60)
    supersedes: int | None = None


class Why(BaseModel):
    why: str = Field("", max_length=1000)


def register(app: FastAPI, *, con, f: Factory, wake=lambda: None) -> None:
    def who(request: Request) -> str:
        return (getattr(request.state, "user", None) or {}).get("email", "local")

    def knowledge():
        return knowledge_part.builtin(f, con)

    def attempt(fn, *args, **more):
        try:
            return fn(knowledge().con, *args, now=time.time(), **more)
        except decisions.DecisionError as e:
            raise HTTPException(e.status, str(e)) from None

    @app.get("/api/projects/{id}/system")
    def system(id: str):
        return {**knowledge().scope(id).view(), "enabled": f.spec.system_map.enabled}

    @app.post("/api/projects/{id}/system/refresh")
    def refresh(id: str):
        # The runner fetches; a request never does.
        system_map.ask(knowledge().con, projects.project_repo_names(con, id))
        wake()
        return {"asked": True}

    @app.get("/api/projects/{id}/decisions")
    def list_decisions(id: str):
        return attempt(decisions.listed, id)

    @app.post("/api/projects/{id}/decisions")
    def propose(id: str, body: NewDecision, request: Request):
        return attempt(decisions.propose, id, by=who(request), **body.model_dump())

    @app.post("/api/projects/{id}/decisions/{decision}/activate")
    def activate(id: str, decision: int, request: Request):
        return attempt(decisions.activate, id, decision, by=who(request))

    @app.post("/api/projects/{id}/decisions/{decision}/retire")
    def retire(id: str, decision: int, body: Why, request: Request):
        return attempt(decisions.retire, id, decision, by=who(request), why=body.why)
