from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from swfactory import alerts, db, security_part
from swfactory.config import load_factory
from swfactory.githost import FakeGitHost
from swfactory.harness.fake import FakeHarness
from swfactory.orchestrator import Orchestrator
from swfactory.runner import LocalRunner
from swfactory.tracker.local import LocalTracker
from swfactory.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
HOUR = 3600.0

# The factory has to work without any one of its parts. With swf-knowledge or swf-security uninstalled these tests run
# with that part `off`; without one that every ticket needs, with a stand-in. The tests about it are left out: files
# that import it, and tests that ask for `knows`, `secures` or `shipped` (our own factory.yaml, which names them all).
KNOWS = importlib.util.find_spec("swf_knowledge") is not None
SECURES = importlib.util.find_spec("swf_security") is not None
INSTEAD = {"knowledge": "off", "security": "off", "release": "off"}
INSTEAD |= {part: f"standin_{part}:make" for part in ("planning", "execution")}
OFF = {part: other for part, other in INSTEAD.items() if importlib.util.find_spec(f"swf_{part}") is None}
if any(other != "off" for other in OFF.values()):  # processes that a test starts have to find the stand-in too
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).parent), os.environ.get("PYTHONPATH")]))
collect_ignore = [
    p.name
    for p in Path(__file__).parent.glob("test_*.py")
    if any(re.search(rf"^(from|import) swf_{part}", p.read_text(), re.M) for part in OFF)
]


@pytest.fixture
def knows():
    if not KNOWS:
        pytest.skip("swf-knowledge is not installed")


@pytest.fixture
def secures():
    if not SECURES:
        pytest.skip("swf-security is not installed")


@pytest.fixture
def shipped():
    if OFF:
        pytest.skip(f"not installed: {', '.join(OFF)}")


@pytest.fixture(autouse=True)
def quiet_desktop(monkeypatch):
    """No test shows a real macOS notification."""
    monkeypatch.setattr(alerts, "notify_macos", lambda title, message: None)
    yield
    alerts._POOL.submit(lambda: None).result()  # the last alert is out before the stand-ins go away


def commit(path: Path, files: dict[str, str | bytes]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True)  # noqa: E731
    if not (path / ".git").exists():
        git("init", "-q", "-b", "main")
    for rel, body in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_bytes(body.encode() if isinstance(body, str) else body)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    return path


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, hours: float) -> None:
        self.t += hours * HOUR


FIXTURE_FILES = {
    "calc/__init__.py": "def add(a, b):\n    return a + b\n",
    "tests/__init__.py": "",
    "tests/test_calc.py": (
        "import unittest\n\nfrom calc import add\n\n\nclass AddTest(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
    ),
    "server.py": (
        "import json, sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "from urllib.parse import parse_qs, urlparse\n\nimport calc\n\n\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        u, q = urlparse(self.path), parse_qs(urlparse(self.path).query)\n"
        "        try:\n"
        "            if u.path == '/health':\n"
        "                code, body = 200, {'ok': True}\n"
        "            elif u.path.startswith('/api/') and hasattr(calc, u.path[5:]):\n"
        "                fn = getattr(calc, u.path[5:])\n"
        "                code, body = 200, {'result': fn(int(q['a'][0]), int(q['b'][0]))}\n"
        "            else:\n"
        "                code, body = 404, {'error': 'not found'}\n"
        "        except Exception as e:\n"
        "            print(f'ERROR {self.path}: {type(e).__name__}: {e}', file=sys.stderr, flush=True)\n"
        "            code, body = 500, {'error': type(e).__name__}\n"
        "        data = json.dumps(body).encode()\n"
        "        self.send_response(code)\n"
        "        self.send_header('Content-Type', 'application/json')\n"
        "        self.end_headers()\n"
        "        self.wfile.write(data)\n\n"
        "    def log_message(self, fmt, *args):\n"
        "        print(fmt % args, file=sys.stderr, flush=True)\n\n\n"
        "HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n"
    ),
    ".factory/profile.yaml": (
        "name: calc\ncommands:\n  install: {}\n  test:\n    unit: python3 -m unittest discover -s tests -q\n"
        "  perf: 'true'\n"
        "sensitive_paths: [calc/secret.py]\n"
        "sealed:\n  dir: tests/sealed\n  command: python3 -m unittest -q {path}\n"
        "test_suites:\n  unit: { fixtures: tests/test_calc.py }\n"
        "release:\n  start: python3 server.py {port}\n  health: /health\n"
        "  traffic: ['/api/add?a=2&b=3', '/api/sub?a=5&b=3', '/api/div?a=1&b=0', '/api/div?a=8&b=2']\n"
    ),
    ".factory/index/INDEX.toon": (
        "# INDEX · calc\ntopics[1]{id,summary,entry,symbols,files}:\n"
        "  calc,Arithmetic helpers add subtract,calc/__init__.py:1-2,add,calc/__init__.py;tests/test_calc.py\n"
    ),
    ".factory/index/patterns.toon": (
        "patterns[1]{id,rule,confidence,examples,exceptions}:\n"
        "  plain-functions,Helpers are plain functions,1.0,calc/__init__.py:1-2,none\n"
    ),
}


def make_origin(tmp: Path) -> Path:
    """A tiny repo with a profile and an agent-ready index, published as a bare 'origin'."""
    src = tmp / "fixture-src"
    for rel, body in FIXTURE_FILES.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(body)
    git = lambda *a, cwd=src: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    origin = tmp / "origin.git"
    git("clone", "-q", "--bare", str(src), str(origin), cwd=tmp)
    return origin


@pytest.fixture
def factory_root(tmp_path: Path) -> Path:
    """A private copy of the factory definition, so tests can edit it and keep state out of the repo."""
    dst = tmp_path / "factory"
    shutil.copytree(
        ROOT,
        dst,
        ignore=shutil.ignore_patterns(
            ".venv*",
            "*.nosync",
            "__pycache__",
            "console-web",
            "node_modules",
            "cases",
            ".pytest_cache",
            "tests",
            "src",
            "sandbox",
            ".ruff_cache",
            "uv.lock",
        ),
    )
    origin = make_origin(tmp_path)
    cfg = yaml.safe_load((dst / "factory.yaml").read_text())
    cfg["runner"]["kind"] = "local"
    cfg["subsystems"] = {**cfg["subsystems"], **OFF}
    cfg["verify"] = {"e2e": False, "perf": False}
    cfg["release"] = {"enabled": False}  # tests that release turn it on with local staging
    cfg["repos"] = {"pilot-tasktracker": {"url": str(origin), "default_branch": "main"}}
    cfg["self_improvement"]["repo_url"] = ""  # tests never open PRs on the real factory repo
    cfg["self_improvement"]["min_failures"] = 1  # most tests drive one failing run; the default (3) has its own test
    (dst / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    return dst


class Line:
    """A factory line wired to a local tracker, a fake model and a fake clock."""

    def __init__(self, root: Path, script=None, hold=("implement",)):
        self.clock = Clock()
        self.f = load_factory(root)
        self.con = db.connect(":memory:")
        self.tracker = LocalTracker(":memory:", bot=self.f.spec.tracker.bot, clock=self.clock)
        self.harness = FakeHarness(script)
        self.notes: list[tuple[str, str]] = []
        self.githost = FakeGitHost()
        self.runner = LocalRunner()
        self.workspace = Workspace(root / "work", identity=("Factory Test", "factory@test"))
        self.origin = Path(self.f.spec.repos["pilot-tasktracker"].url)
        self.orch = Orchestrator(
            self.f,
            self.con,
            self.tracker,
            self.harness,
            clock=self.clock,
            notify=lambda title, msg, **_: self.notes.append((title, msg)),
            workspace=self.workspace,
            runner=self.runner,
            githost=self.githost,
        )
        if hold:
            db.set_control(self.con, "hold", ",".join(hold))

    @property
    def kcon(self):
        """The knowledge part's own database."""
        return self.orch.knowledge.con

    @property
    def lab(self):
        """What the security part works with."""
        return security_part.builtin(self.f, self.con, self.clock, self.harness).lab

    @property
    def scon(self):
        """The security part's own database."""
        return self.lab.con

    def ticket(
        self,
        title="Filter tasks by status and priority",
        desc="Users need to filter the task list so they can focus on what matters.",
        reporter="alice",
        issue_type="Story",
    ) -> str:
        return self.tracker.create("FACT", title, desc, reporter, issue_type, assignee=self.f.spec.tracker.bot).key

    def say(self, key: str, text: str, author: str = "alice") -> None:
        self.tracker.add_comment(key, text, author=author)

    def tick(self) -> dict:
        return self.orch.tick()

    def state(self, key: str) -> str:
        return self.orch.ticket(key).state

    def bot_comments(self, key: str) -> list[str]:
        return [c.body for c in self.tracker.comments(key) if c.author == self.f.spec.tracker.bot]

    def transitions(self, key: str) -> list[tuple[str | None, str]]:
        return [
            (r["from_state"], r["to_state"])
            for r in self.con.execute("SELECT * FROM transitions WHERE ticket = ? ORDER BY id", (key,))
        ]

    def events(self, kind: str) -> list:
        return self.con.execute("SELECT * FROM events WHERE kind = ?", (kind,)).fetchall()


@pytest.fixture
def line(factory_root: Path) -> Line:
    return Line(factory_root)


@pytest.fixture
def make_line(factory_root: Path):
    return lambda script=None: Line(factory_root, script)


@pytest.fixture
def build_line(factory_root: Path):
    """A line that builds (no hold at implement), on the fixture repo with a local runner and a fake Git host."""
    return lambda script=None: Line(factory_root, script, hold=())
