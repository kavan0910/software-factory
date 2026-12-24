"""The Security page: open flaws, scans, proofs and the assistant, each limited to the projects a person can see."""

from __future__ import annotations

import time
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from swf_records.parts import NoAnswer, NoBudget
from swf_security import source_review, view

from .. import projects, security_part
from ..harness import RealCallsDisabled


class ReasonBody(BaseModel):
    reason: str


class ChatTurn(BaseModel):
    who: Literal["you", "assistant"]
    text: str = Field(max_length=2000)


class AskBody(BaseModel):
    question: str = Field(max_length=1000)
    history: list[ChatTurn] = Field(default=[], max_length=20)


def register(app: FastAPI, *, con, ops, who, seen) -> None:
    f = ops.f

    def lab():
        return security_part.builtin(ops.f, con).lab

    def finding_repo(request: Request, kind: str, fid: int) -> str:
        """The finding's repo, when the person may act there. One in another project does not exist for them."""
        repo = view.repo_of(lab().con, kind, fid)
        read, act_on = (projects.repos_for(con, request.state.access, need) for need in ("viewer", "operator"))
        if repo is None or (read is not None and repo not in read):
            raise HTTPException(404, f"no finding {fid}")
        if act_on is not None and repo not in act_on:
            raise HTTPException(403, "your role in this project cannot do that")
        return repo

    @app.get("/api/security")
    def security(request: Request):
        access = request.state.access
        read, act_on = (projects.repos_for(con, access, need) for need in ("viewer", "operator"))
        v = view.view(lab(), time.time(), read, seen(request))
        return {**v, "can_act": sorted(f.spec.repos if act_on is None else act_on)}

    @app.post("/api/security/scan")
    def security_scan(request: Request):
        repos = projects.repos_for(con, request.state.access, "operator")
        if repos is not None and not repos:
            raise HTTPException(403, "your role cannot start a scan")
        started = view.request_scan(lab(), by=who(request), repos=repos)
        ops.wake()
        return {"ok": True, "already_asked": not started}

    @app.get("/api/security/proof/{fid}")
    def security_proof(fid: int, request: Request):
        finding_repo(request, "attack", fid)
        return view.proof(lab(), fid, by=who(request), now=time.time())

    @app.post("/api/security/ask")
    def security_ask(body: AskBody, request: Request):
        if len(body.question.strip()) < 3:
            raise HTTPException(400, "ask a question first")
        repos = projects.repos_for(con, request.state.access, "operator")  # an answer costs a model call
        if repos is not None and not repos:
            raise HTTPException(403, "your role cannot ask")
        try:
            return view.ask(lab(), body.question, [m.model_dump() for m in body.history], repos, seen(request))
        except (RealCallsDisabled, NoBudget, NoAnswer) as e:
            raise HTTPException(409, str(e)) from None

    @app.post("/api/security/source/{fid}/dismiss")
    def security_dismiss(fid: int, body: ReasonBody, request: Request):
        finding_repo(request, "source", fid)
        try:
            source_review.dismiss(lab(), fid, body.reason, by=who(request))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"ok": True}

    @app.post("/api/security/source/{fid}/file")
    def security_file(fid: int, request: Request):
        finding_repo(request, "source", fid)
        try:
            key = security_part.file_ticket(f, con, ops.tracker, fid, request.state.access)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        ops.wake()
        return {"ok": True, "ticket": key}
