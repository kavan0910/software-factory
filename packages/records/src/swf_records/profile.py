"""What a repo says about itself in .factory/profile.yaml: the commands that install, test and run it, its sensitive
paths, and how a release of it is started. A `sandbox:` section can override commands when they run in a sandbox (for
example, the image already has Playwright's browsers, and installing them with --with-deps needs root).
"""

from __future__ import annotations

import fnmatch

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .releases import ReleaseProfile

# Paths that need a flagged plan in every repo, whatever its profile says: CI definitions run with the repo's secrets
# as soon as a branch is pushed, before any person has reviewed them (SEC-4).
ALWAYS_SENSITIVE = [".github/**"]


def is_sensitive(rel: str, globs: list[str]) -> bool:
    """Case-insensitive glob match against the profile's sensitive paths plus ALWAYS_SENSITIVE."""
    low = rel.casefold()
    return any(fnmatch.fnmatchcase(low, g.casefold()) for g in [*globs, *ALWAYS_SENSITIVE])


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


def parse_profile(text: str, sandbox: bool = False) -> RepoProfile:
    data = yaml.safe_load(text)
    if sandbox and isinstance(data.get("sandbox"), dict):
        data["commands"] = _merge(data.get("commands", {}), data["sandbox"].get("commands", {}))
    results = (data.get("test_suites", {}).get("perf", {}) or {}).get("results")
    if results:
        data["perf_results"] = results
    return RepoProfile.model_validate(data)
