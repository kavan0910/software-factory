"""The part with no factory beside it: a small app with a real flaw, attacked on this machine."""

from __future__ import annotations

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from swf_records import load
from swf_records.parts import Answer, NoAnswer
from swf_records.replies import Edit, ExploitPlan, ReconReport, TriageReport
from swf_records.testing import SecurityContract
from swf_security import campaign, cli, code, retest, source_review, tables, view

ORDER = "GET /api/orders/{order_id}"
OPENAPI = {
    "openapi": "3.1.0",
    "paths": {
        "/api/register": {"post": {}},
        "/api/orders": {"post": {}},
        "/api/orders/{order_id}": {"get": {}},
        "/api/about": {"get": {}},
    },
}


def app(guarded: bool) -> str:
    """Accounts and orders. Without the guard anyone who is signed in reads anyone's order."""
    orders: dict[int, tuple[str, str]] = {}

    class App(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def say(self, code, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def who(self):
            return self.headers.get("Authorization", "").removeprefix("Bearer ")

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if self.path == "/api/register":
                return self.say(201, {"access_token": f"tok-{body['email']}"})
            if not self.who():
                return self.say(401, {})
            orders[len(orders) + 1] = (self.who(), body.get("note", ""))
            self.say(201, {"id": len(orders), "note": body.get("note", "")})

        def do_GET(self):  # noqa: N802
            if self.path == "/openapi.json":
                return self.say(200, OPENAPI)
            if not self.who():
                return self.say(401, {})
            if self.path == "/api/about":
                return self.say(200, {"name": "Shop"})
            owner, note = orders.get(int(self.path.rsplit("/", 1)[1]), ("", ""))
            if not owner or (guarded and owner != self.who()):
                return self.say(404, {})
            self.say(200, {"id": 1, "note": note})

    server = ThreadingHTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


@pytest.fixture(scope="module")
def urls():
    return {"open": app(False), "shut": app(True)}


def git(tree: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *who, *args], cwd=tree, check=True, capture_output=True)


ROUTES = """from fastapi import APIRouter

router = APIRouter()


@router.get('/api/orders/{order_id}')
def order(order_id):
    return 1
"""


@pytest.fixture
def repo(tmp_path):
    src = tmp_path / "shop"
    src.mkdir()
    (src / "app.py").write_text(ROUTES)
    (src / "README.md").write_text("# Shop\n")
    git(src, "init", "-q", "-b", "main")
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "x")
    return src


@pytest.fixture
def home(tmp_path, repo):
    h = tmp_path / ".security"
    assert cli.main(["--home", str(h), "init"]) == 0
    (h / cli.FILE).write_text(f"repos:\n  shop: {repo}\n")
    return h


@pytest.fixture
def part(home):
    return cli.open_home(home)


def on(part, target: str, control: str | None = None) -> None:
    def staging(tree, scope, name):
        s = campaign.LocalStaging(target, control=control)
        s.scope = scope
        return s

    part.staging = staging


class TestOurs(SecurityContract):
    REPO = "shop"

    @pytest.fixture(autouse=True)
    def _home(self, home):
        self.home = home

    def make(self):
        return cli.open_home(self.home)


def test_a_flaw_is_found_and_proven_with_no_model(part, urls):
    on(part, urls["open"])
    res = part.attack([], repo="shop", name="rt-1")
    [f] = res["findings"]
    assert ORDER in str(f)
    assert any("no model" in g for g in res["gaps"])  # what was not looked at is said
    [rec] = part.findings(["shop"])
    assert (rec.severity, rec.cwe, rec.proven) == ("high", "CWE-639", True) and rec.proof.still_works is None
    # and it closes only when the same attack is refused
    assert part.verify(int(rec.id.split("-")[1]), "rt-2")["outcome"] == "reproduced"
    assert part.findings(["shop"])[0].proof.still_works is True
    on(part, urls["shut"])
    assert part.verify(int(rec.id.split("-")[1]), "rt-3")["status"] == "fixed"
    assert part.findings(["shop"])[0].status == "fixed"


def test_a_safe_app_has_no_findings(part, urls):
    on(part, urls["shut"])
    assert part.attack([], repo="shop", name="rt-1")["findings"] == [] == part.findings(["shop"])


def test_a_change_is_stopped_for_what_it_opens_and_not_for_what_was_there(home, repo, urls, monkeypatch, capsys):
    git(repo, "checkout", "-q", "-b", "mine")
    (repo / "app.py").write_text(ROUTES + "\n# changed\n")
    real = cli.open_home

    def check(target, control):
        def opened(h):
            p = real(h)
            on(p, target, control)
            return p

        monkeypatch.setattr(cli, "open_home", opened)
        code_ = cli.main(["--home", str(home), "check", "--tree", str(repo), "--base", "main"])
        return code_, capsys.readouterr()

    code_, out = check(urls["open"], urls["shut"])
    assert code_ == 1 and ORDER in out.out and "body_contains" not in out.out
    assert check(urls["open"], urls["open"])[0] == 0  # main has it too: advice
    (repo / "app.py").write_text(ROUTES + "\n\n@router.get('/api/about')\ndef about():\n    return 2\n")
    code_, out = check(urls["shut"], urls["shut"])
    assert code_ == 0 and "1 routes this change can reach were not attacked" in out.out  # said, and not a failure
    # an attack that fits and was left out is not that: the check did not cover the change
    (repo / "app.py").write_text(ROUTES + "\n# changed\n")
    for limit, value in (("GATE_S", -1), ("CHANGED", 0)):
        with monkeypatch.context() as m:
            m.setattr(retest, limit, value)
            code_, out = check(urls["shut"], urls["shut"])
        assert code_ == 3 and "left out: too many routes, or no time" in out.err, limit
    # it could not be tried: never a pass, and it says why
    code_, out = check("http://127.0.0.1:9", "http://127.0.0.1:9")
    assert code_ == 3 and "did not say what it serves" in out.err
    (home / "scope.yaml").unlink()
    code_, out = check(urls["shut"], urls["shut"])
    assert code_ == 3 and "not checked: FileNotFoundError" in out.err


def test_a_scan_says_what_it_did_not_do(home, monkeypatch, capsys):
    report = {"gitleaks": [], "trivy": {}, "semgrep": {"paths": {"scanned": ["app.py"]}, "results": []}}
    scan = source_review.scan
    monkeypatch.setitem(scan.__kwdefaults__, "run_scanner", lambda name, tree, out: report[name])
    run = lambda: cli.main(["--home", str(home), "scan"])  # noqa: E731
    assert run() == 0 and "no model read the source" in capsys.readouterr().err
    del report["trivy"]
    assert run() == 3 and "trivy did not run" in capsys.readouterr().err
    report["trivy"] = {}
    about = {"severity": "ERROR", "message": "m"}
    found = {"check_id": "x.sqli", "path": "app.py", "start": {"line": 3}, "extra": about}
    report["semgrep"]["results"] = [found]
    assert run() == 1
    assert not list((home / "work").iterdir())  # the copy is gone
    assert cli.main(["--home", str(home), "export", "--format", "records"]) == 0
    text = capsys.readouterr().out
    [rec] = json.loads(text[text.index("[") :])
    assert load(rec).private and rec["schema"] == "factory.finding/1"


class Scripted:
    parallel = False

    def __init__(self):
        self.asked = []

    def ask(self, key, role, inputs):
        self.asked.append((key, role))
        if role == "triage":
            fix = TriageReport(severity="critical", title="Orders of others", impact="i", cwe="CWE-639", fix="f")
            return Answer(fix, 0.5)
        return Answer({"recon": ReconReport(), "exploit": ExploitPlan(probe_ops=[ORDER])}[role], 0.5)

    def spent(self, keys, real=False):
        return 0.5 * len(self.asked)


class Desk:
    def __init__(self):
        self.got = []

    def file(self, title, body, severity, repo, exercise):
        self.got.append((title, severity, repo, exercise))
        return "SHOP-1", ""


def test_a_model_and_a_desk_are_used_when_there_are_any(part, urls):
    part.lab.model, part.lab.desk = Scripted(), Desk()
    on(part, urls["open"])
    [f] = part.attack([], repo="shop", name="rt-1")["findings"]
    assert {r for _, r in part.lab.model.asked} == {"recon", "exploit", "triage"}
    assert part.lab.desk.got == [("Orders of others", "critical", "shop", False)] and f["ticket"] == "SHOP-1"


def test_asking_without_a_model_says_so(part):
    with pytest.raises(NoAnswer):
        view.ask(part.lab, "What is open?", [])


def test_the_database_and_the_folder_are_the_owners_alone(home, part):
    assert (home / "security.db").stat().st_mode & 0o077 == 0 and home.stat().st_mode & 0o077 == 0
    ignored = (home / ".gitignore").read_text().split()
    assert {"security.db*", "runs/", "work/"} <= set(ignored)
    assert cli.main(["--home", str(home), "init"]) == 2  # never over what is there
    assert tables.connect(home / "security.db").execute("PRAGMA user_version").fetchone()[0] == tables.VERSION


def test_no_command_takes_an_address():
    p = cli.parser()
    sub = next(a for a in p._actions if a.choices and "attack" in a.choices)
    options = {o for c in sub.choices.values() for a in c._actions for o in a.option_strings}
    assert not {o for o in options if any(w in o for w in ("url", "host", "target", "api", "base-"))}
    for args in (["attack", "https://example.com"], ["check", "--url", "https://example.com"]):
        with pytest.raises(SystemExit):
            p.parse_args(args)


@pytest.mark.parametrize("path", ["../out.txt", ".git/config", "/etc/x"])
def test_a_plant_stays_inside_its_copy(tmp_path, path):
    (tmp_path / "copy").mkdir()
    with pytest.raises(ValueError):
        code.Clones(dict, tmp_path).edit(tmp_path / "copy", [Edit(path=path, action="write", content="x")])
