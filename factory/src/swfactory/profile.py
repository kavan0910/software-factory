"""A repo's .factory/profile.yaml: the commands the factory runs (install, test, e2e, perf, lint), its suites and its
sensitive paths. A `sandbox:` section can override commands when they run in the Docker sandbox (for example, the
image already has Playwright's browsers, and installing them with --with-deps needs root).
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Commands(BaseModel):
    model_config = ConfigDict(extra="allow")
    install: dict[str, str] = {}
    build: str | None = None
    lint: str | None = None
    test: dict[str, str] = {}
    e2e: str | None = None
    perf: str | None = None
    # Does this repo still work with a service it calls? Run by the service's tickets with that service's code in
    # $FACTORY_PROVIDER_DIR: first as main has it, then as the ticket leaves it (knowledge/impact.py).
    contract: str | None = None


class SealedSpec(BaseModel):
    """Where sealed acceptance scenarios run (R6.4). `command` runs once per scenario when it contains {path}
    (the scenario's repo-relative path) or {name} (its file name), otherwise once for the whole {dir}."""

    dir: str
    command: str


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


class FlagsProfile(BaseModel):
    """Feature flags (flags.py). `file` lists them, {"name": {"default": false}}; the app reads {"name": percent} from
    `env`, turns a flag on for that share of its users and treats a missing one as off."""

    file: str = Field(pattern=r"^([A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.json$")
    env: str = Field("APP_FEATURE_FLAGS", pattern=r"^[A-Z][A-Z0-9_]*FLAGS$")


class VisualProfile(BaseModel):
    """The pages verify opens when a change touches the UI (design.py). `start` serves the app from the repo root in the
    sandbox, on {port}; pages are opened signed out."""

    start: str = Field(min_length=1)
    pages: list[str] = Field(min_length=1, max_length=20)
    width: int = Field(1280, ge=320, le=2560)
    paths: list[str] = ["*.tsx", "*.jsx", "*.vue", "*.svelte", "*.html", "*.css", "*.scss"]


class RepoProfile(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    commands: Commands
    sealed: SealedSpec | None = None
    release: ReleaseProfile | None = None
    flags: FlagsProfile | None = None
    visual: VisualProfile | None = None
    sensitive_paths: list[str] = []
    perf_results: str = "perf/results/locust_stats.csv"

    def fixtures(self) -> list[str]:
        """The fixture files the profile's test suites declare (how a test reaches the app and signs in)."""
        suites = (self.model_extra or {}).get("test_suites") or {}
        return list(dict.fromkeys(s["fixtures"] for s in suites.values() if isinstance(s, dict) and s.get("fixtures")))


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out.get(k, {}), v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_profile(worktree: Path, rel: str = ".factory/profile.yaml", sandbox: bool = False) -> RepoProfile:
    return parse_profile((worktree / rel).read_text(), sandbox)


def load_profile_at(worktree: Path, commit: str, rel: str = ".factory/profile.yaml", sandbox: bool = False):
    """The profile as a reviewed commit has it, read through the factory's own git dir (SEC-2).

    A ticket's worktree is writable from the sandbox, so its copy of the profile (sensitive paths, the commands verify
    runs, where sealed scenarios go) cannot be trusted mid-ticket. Returns (profile, sha256 of the text)."""
    import hashlib

    from .workspace import _git

    text = _git(worktree, "show", f"{commit}:{rel}")
    return parse_profile(text, sandbox), hashlib.sha256(text.encode()).hexdigest()


def parse_profile(text: str, sandbox: bool = False) -> RepoProfile:
    data = yaml.safe_load(text)
    if sandbox and isinstance(data.get("sandbox"), dict):
        data["commands"] = _merge(data.get("commands", {}), data["sandbox"].get("commands", {}))
    results = (data.get("test_suites", {}).get("perf", {}) or {}).get("results")
    if results:
        data["perf_results"] = results
    return RepoProfile.model_validate(data)
