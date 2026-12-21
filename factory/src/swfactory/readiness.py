"""Is a repo ready for the factory? Reads the default branch (never runs anything in it) and says what is missing, why
it matters and how to fix it.

Three results: `blocked` (tickets on this repo would fail), `gaps` (they run, with a weaker safety net) and `ready`.
The factory cannot write a repo's own profile (no agent may edit .factory/), so for that a starting point is suggested
from the files found; the other gaps can be filed as ordinary tickets.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import yaml

from . import db
from .config import Factory
from .profile import parse_profile
from .retention import redact
from .workspace import WorkspaceError, _git

FETCH_TIMEOUT_S = 120
_TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+\.py$|[._](test|spec)\.[jt]sx?$|_test\.(go|py)$")
_LOCKS = {
    "pyproject.toml": ("uv.lock", "poetry.lock", "pdm.lock", "requirements.txt"),
    "package.json": ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"),
    "go.mod": ("go.sum",),
    "Gemfile": ("Gemfile.lock",),
    "Cargo.toml": ("Cargo.lock",),
}


class Tree:
    """The default branch as git has it: file names and contents, without a checkout."""

    def __init__(self, store: Path, url: str, branch: str):
        self.dir = store
        fresh = not (store / "HEAD").exists()
        store.mkdir(parents=True, exist_ok=True)
        try:
            if fresh:
                _git(store, "init", "--quiet", "--bare")
            _git(store, "fetch", "--quiet", "--depth", "1", "--", url, branch, timeout=FETCH_TIMEOUT_S)
        except BaseException:
            if fresh:
                shutil.rmtree(store, ignore_errors=True)
            raise
        self.sha = _git(store, "rev-parse", "FETCH_HEAD").strip()
        self.files = _git(store, "ls-tree", "-r", "-z", "--name-only", self.sha).split("\0")[:-1]
        self._set = set(self.files)

    def has(self, path: str) -> bool:
        return path in self._set

    def text(self, path: str) -> str:
        return _git(self.dir, "show", f"{self.sha}:{path}") if path in self._set else ""


def check(tree: Tree, profile_path: str = ".factory/profile.yaml") -> dict:
    """{level, items: [{id, title, ok, blocks, why, fix, ticket}], suggested_profile}. `ticket`: this gap can be filed
    as a ticket (it needs a profile to run at all, and no agent may write .factory/)."""
    items: list[dict] = []

    def item(id: str, ok, title: str, why: str, fix: str, *, blocks: bool = False, ticket: str = "") -> None:
        items.append(
            {"id": id, "ok": bool(ok), "title": title, "why": why, "fix": fix, "blocks": blocks, "ticket": ticket}
        )

    profile, problem = None, ""
    if not tree.has(profile_path):
        problem = f"There is no {profile_path} on the default branch."
    else:
        try:
            profile = parse_profile(tree.text(profile_path))
        except Exception as e:  # any shape of bad YAML or bad fields is the same answer: it can't be read
            problem = f"{profile_path} can't be read: {str(e).splitlines()[0][:200]}"
    item(
        "profile",
        profile is not None,
        "Factory profile",
        problem or "It tells the factory how to install, test and lint this repo.",
        f"Add {profile_path}. A starting point made from this repo's files is below; check it before you commit it.",
        blocks=True,
    )
    cmds = profile.commands if profile else None
    item(
        "tests",
        cmds and cmds.test,
        "Tests the factory can run",
        "Without a test command, nothing proves that a change works.",
        "Set `commands.test` in the profile.",
        blocks=True,
    )
    manifests = [f for f in tree.files if f.rsplit("/", 1)[-1] in _LOCKS and "node_modules/" not in f]
    item(
        "install",
        cmds and (cmds.install or not manifests),
        "Install steps",
        "Each ticket starts in an empty container, so it needs to know how to install dependencies.",
        "Set `commands.install` in the profile.",
    )
    test_files = [f for f in tree.files if _TEST_FILE.search(f)]
    item(
        "test-files",
        test_files,
        "Existing tests",
        "Agents copy the style of the tests they find, and need them to see what a change breaks.",
        "Add tests for the main behaviour first.",
        ticket="Add tests for the main behaviour",
    )
    item(
        "lint",
        cmds and cmds.lint,
        "Lint command",
        "Lint catches style and simple mistakes before a person reviews.",
        "Set `commands.lint` in the profile.",
    )
    item(
        "sealed",
        profile and profile.sealed,
        "Hidden acceptance tests",
        "QA writes tests the Dev never sees, so a change can't be shaped to pass them.",
        "Add a `sealed:` section with a folder and a command to the profile.",
    )
    fixtures = profile.fixtures() if profile else []
    lost = [f for f in fixtures if not tree.has(f)]
    item(
        "fixtures",
        fixtures and not lost,
        "Test fixtures",
        f"The profile names {', '.join(lost)}, which is not in the repo."
        if lost
        else "They show QA how a test reaches the app and signs in. Without them hidden tests often can't.",
        "Set `test_suites.<name>.fixtures` in the profile to the file your tests share, such as conftest.py.",
    )
    item(
        "sensitive",
        profile and profile.sensitive_paths,
        "Sensitive files",
        "Files listed here (sign-in, payments, migrations) always need a person to approve the plan.",
        "List them under `sensitive_paths` in the profile.",
    )
    item(
        "index",
        tree.has(".factory/index/INDEX.toon"),
        "Code index for agents",
        "It lets agents find the right files instead of guessing, which costs less.",
        "Run the agent-ready skill in the repo (skills/agent-ready) and commit .factory/index/.",
    )
    unlocked = [
        m
        for m in manifests
        if not any(tree.has(m[: -len(m.rsplit("/", 1)[-1])] + lock) for lock in _LOCKS[m.rsplit("/", 1)[-1]])
        and not (m.endswith("package.json") and any(tree.has(x) for x in _LOCKS["package.json"]))  # a workspace
    ]
    item(
        "lockfile",
        not unlocked,
        "Pinned dependencies",
        f"No lock file beside {', '.join(unlocked[:3])}, so two runs can install different versions."
        if unlocked
        else "Every run installs the same versions.",
        "Commit the package manager's lock file.",
        ticket="Commit lock files so installs are repeatable",
    )
    ci = any(f.startswith(".github/workflows/") or f in (".gitlab-ci.yml", "azure-pipelines.yml") for f in tree.files)
    item(
        "ci",
        ci,
        "CI on pull requests",
        "A second check that does not depend on the factory's own computer.",
        "Add a workflow that runs the tests on every pull request.",
        ticket="Run the tests in CI on every pull request",
    )
    readme = next((f for f in tree.files if "/" not in f and f.lower().startswith("readme")), None)
    item(
        "readme",
        readme and len(tree.text(readme).strip()) >= 200,
        "README",
        "Agents and people both start here to learn what the project does and how to run it.",
        "Describe what the project does and how to run and test it.",
        ticket="Describe what the project does and how to run it in the README",
    )
    blocked = any(i["blocks"] and not i["ok"] for i in items)
    level = "blocked" if blocked else "ready" if all(i["ok"] for i in items) else "gaps"
    if blocked:
        for i in items:  # no ticket can run here yet
            i["ticket"] = ""
    return {
        "level": level,
        "passed": sum(i["ok"] for i in items),
        "total": len(items),
        "items": items,
        "suggested_profile": suggest(tree) if profile is None else None,
    }


def suggest(tree: Tree) -> str:
    """A starting profile from what is in the repo. Commands it can't know are left out, never invented."""
    install: dict[str, str] = {}
    test: dict[str, str] = {}
    lint: list[str] = []
    suites: dict[str, dict] = {}
    for m in [f for f in tree.files if f.count("/") <= 1]:
        folder, _, name = m.rpartition("/")
        label = folder or "app"
        at = folder or "."
        if name == "pyproject.toml":
            body = tree.text(m)
            uv = tree.has(f"{folder}/uv.lock" if folder else "uv.lock")
            run = f"uv run --directory {at}" if uv else f"cd {at} &&"
            install[label] = f"uv sync --directory {at}" if uv else f"pip install -e {at}"
            if "pytest" in body or any(f.startswith(folder) and _TEST_FILE.search(f) for f in tree.files):
                test[label] = f"{run} pytest"
                shared = next(
                    (f for f in tree.files if f.startswith(folder) and f.endswith("tests/conftest.py")),
                    None,
                )
                if shared:
                    suites[label] = {"fixtures": shared}
            if "ruff" in body:
                lint.append(f"{run} ruff check .")
        elif name == "package.json":
            try:
                scripts = json.loads(tree.text(m)).get("scripts") or {}
            except ValueError:
                continue
            key = label if label not in install else f"{label}-js"
            locked = tree.has(f"{folder}/package-lock.json" if folder else "package-lock.json")
            install[key] = f"npm {'ci' if locked else 'install'} --prefix {at}"
            if "no test specified" not in scripts.get("test", "no test specified"):
                test[key] = f"npm --prefix {at} test"
            if "lint" in scripts:
                lint.append(f"npm --prefix {at} run lint")
        elif name == "go.mod":
            install[label], test[label] = f"cd {at} && go mod download", f"cd {at} && go test ./..."
            lint.append(f"cd {at} && go vet ./...")
    commands: dict = {"install": install, "test": test}
    if lint:
        commands["lint"] = " && ".join(f"({x})" if x.startswith("cd ") else x for x in lint)
    out: dict = {"name": "", "commands": commands}
    if suites:
        out["test_suites"] = suites
    out["sensitive_paths"] = []
    return yaml.safe_dump(out, sort_keys=False, width=120)


# ------------------------------------------------------------------ for one repo of this factory


def _key(repo: str) -> str:
    return f"readiness:{repo}"


def run(f: Factory, con: sqlite3.Connection, repo: str, now: float | None = None) -> dict:
    """Fetch the repo's default branch, check it, and remember the result."""
    spec = f.spec.repos[repo]
    at = now or time.time()
    try:
        tree = Tree(f.path(f.spec.paths.work) / "readiness" / repo, spec.url, spec.default_branch)
        res = {"repo": repo, "at": at, "sha": tree.sha, "error": None, **check(tree, spec.profile)}
        if res["suggested_profile"]:
            res["suggested_profile"] = res["suggested_profile"].replace("name: ''", f"name: {repo}", 1)
    except (WorkspaceError, OSError, subprocess.TimeoutExpired) as e:
        slow = isinstance(e, subprocess.TimeoutExpired)
        why = "it took too long to answer" if slow else redact(str(e)).strip().splitlines()[-1][:300]
        res = {"repo": repo, "at": at, "sha": None, "level": "unknown", "items": [], "passed": 0, "total": 0}
        res |= {"suggested_profile": None, "error": f"The factory can't read this repo: {why}"}
    db.set_control(con, _key(repo), json.dumps(res))
    return res


def last(con: sqlite3.Connection, repo: str) -> dict | None:
    raw = db.get_control(con, _key(repo))
    return json.loads(raw) if raw else None
