"""How a repo says it is run on staging, and how what happened there is judged. Whoever puts a version up measures it;
whether that is good enough is decided by whoever asked, with `over_budget`."""

from __future__ import annotations

import json

from pydantic import BaseModel


class DockerRelease(BaseModel):
    dockerfile: str  # "factory:<path>" = relative to the factory repo, otherwise relative to the repo
    context: str = "."
    port: int = 8000


class ReleaseProfile(BaseModel):
    """How a release of this repo runs on staging and what the canary sends it. `traffic` is one journey: steps
    with {method, path, json, auth, save}; "{n}" is the journey number and saved fields are reusable as "{name}"."""

    start: str | None = None  # local staging: a command run in a checkout of the release; {port} is filled in
    docker: DockerRelease | None = None
    health: str = "/health"
    traffic: list[dict | str] = []


def over_budget(res: dict, error_budget: float, p95_ms: float) -> list[str]:
    """Why a canary run is a breach, in words; empty when it stayed inside both budgets."""
    breach = []
    if res["error_rate"] > error_budget:
        breach.append(f"{res['error_rate']:.1%} of {res['requests']} requests failed (budget {error_budget:.1%})")
    elif not res["requests"]:
        breach.append("no request was sent, so nothing is known about it")
    if res["p95_ms"] > p95_ms:
        breach.append(f"p95 {res['p95_ms']:.0f} ms (budget {p95_ms:.0f} ms)")
    return breach


def curl(base: str, f: dict) -> str:
    data = f" -H 'Content-Type: application/json' -d '{json.dumps(f['json'])}'" if f.get("json") is not None else ""
    return f"curl -s -X {f['method']} '{base}{f['path']}'{data}   # -> {f['status'] or 'no answer'}"
