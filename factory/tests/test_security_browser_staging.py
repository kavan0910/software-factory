"""Browser proofs in the Docker campaign and in the change check, without Docker or Playwright (these run in CI).

The Docker staging is driven with a stand-in for `docker`, to show what it asks for: the frontend is the same build
as the API, it follows the API when that restarts, a frontend that will not build is an answer (inconclusive) and not
a crash. The change check is driven with a stand-in staging, to show that a change to the pages alone is checked."""

import json
import subprocess
import types
from pathlib import Path

import pytest

from swfactory import report
from swfactory.redteam import campaign as rc
from swfactory.redteam import generate, retest, steps

XSS = {
    "version": 1,
    "class": "xss",
    "mode": "stored",
    "cwe": "CWE-79",
    "severity": "high",
    "op": "POST /api/tasks/{task_id}/comments",
    "viewer": "victim",
    "setup": [],
    "view": "/tasks/{task_id}",
}
HTTP = {"version": 1, "class": "access-control", "op": "GET /api/tasks/{task_id}", "cwe": "CWE-639", "setup": []}


class Docker:
    """Records every docker command; answers like a healthy docker. `fail` makes a matching command fail."""

    def __init__(self, outcome=steps.REPRODUCED, fail: str | None = None):
        self.calls: list[list[str]] = []
        self.outcome, self.fail = outcome, fail

    def __call__(self, *args, timeout=900, check=True):
        args = list(args)
        self.calls.append(args)
        if self.fail and self.fail in " ".join(args):
            if check:
                raise RuntimeError(f"{' '.join(args[:4])} failed: boom")
            return subprocess.CompletedProcess(args, 1, "", "boom")
        out = ""
        if args[:2] == ["docker", "inspect"]:
            out = "healthy"
        if "/rt/browser.py" in args or "/rt/steps.py" in args:
            host = next(a.split(":", 1)[0] for a in args if a.endswith(":/out"))
            name = args[args.index("--out") + 1].removeprefix("/out/")
            res = {"outcome": self.outcome, "reason": "stand-in", "control_ok": True, "requests": 4}
            (Path(host) / name).write_text(json.dumps(res))
        return subprocess.CompletedProcess(args, 0, out, "")

    def find(self, *words: str) -> list[list[str]]:
        return [c for c in self.calls if all(w in c for w in words)]


@pytest.fixture
def docker(monkeypatch):
    d = Docker()
    monkeypatch.setattr(rc, "_sh", d)
    monkeypatch.setattr(rc.time, "sleep", lambda s: None)
    return d


def staging(tmp_path: Path, scope: dict | None = None) -> rc.DockerStaging:
    f = types.SimpleNamespace(root=tmp_path / "factory")
    s = rc.DockerStaging(f, None, "c1", scope or {"browser_proofs": [XSS], "max_requests": 500})
    s.images = {"target": "factory-redteam-app:c1-target", "control": "factory-redteam-app:c1-control"}
    s.paths = {"target": tmp_path / "planted", "control": tmp_path / "main"}
    return s


def test_a_browser_proof_runs_in_its_own_locked_down_container_against_the_same_builds_frontend(tmp_path, docker):
    s = staging(tmp_path)
    s._start("target")
    res = s.prove(tmp_path, XSS)
    assert res["outcome"] == steps.REPRODUCED and s.spent == 4
    [build] = docker.find("build", str(tmp_path / "factory/security/staging/Dockerfile.web"))
    assert build[-1] == str(tmp_path / "planted" / "frontend")  # the planted copy's pages, not main's
    [web] = docker.find("run", "-d", "rt-c1-web")
    assert {"--read-only", "--cap-drop", "no-new-privileges", "rt-c1", "frontend"} <= set(web)
    assert web[-1] == "factory-redteam-web:c1-target"
    [run] = docker.find("/rt/browser.py")
    assert {"--rm", "--read-only", "--cap-drop", "ALL", "rt-c1", "http://app:8000", "http://frontend:8080"} <= set(run)
    assert rc.DockerStaging.BROWSER_IMAGE in run
    assert not docker.find("/rt/steps.py")  # not sent to the HTTP engine


def test_the_frontend_is_built_once_and_follows_the_api_when_it_restarts(tmp_path, docker):
    s = staging(tmp_path)
    s._start("target")
    s.prove(tmp_path, XSS)
    s.prove(tmp_path, XSS)
    assert len(docker.find("run", "-d", "rt-c1-web")) == 1  # the second proof reuses the running frontend
    s.prove(tmp_path, XSS, control=True)  # the API restarts on main: nginx would still point at the old container
    runs = docker.find("run", "-d", "rt-c1-web")
    assert len(runs) == 2 and runs[-1][-1] == "factory-redteam-web:c1-control"
    [build] = docker.find("build", "factory-redteam-web:c1-control")
    assert build[-1] == str(tmp_path / "main" / "frontend")
    starts = [i for i, c in enumerate(docker.calls) if c[:4] == ["docker", "run", "-d", "--name"] and "rt-c1-app" in c]
    removed = [i for i, c in enumerate(docker.calls) if c == ["docker", "rm", "-f", "rt-c1-web"]]
    assert all(any(r < st for r in removed) for st in starts)  # the frontend is gone before each API start


def test_an_http_proof_never_builds_a_frontend(tmp_path, docker):
    s = staging(tmp_path)
    s._start("target")
    assert s.prove(tmp_path, HTTP)["outcome"] == steps.REPRODUCED
    assert not docker.find("build") and not docker.find("/rt/browser.py")


def test_a_frontend_that_will_not_build_is_inconclusive_and_the_campaign_goes_on(tmp_path, monkeypatch):
    d = Docker(fail="Dockerfile.web")
    monkeypatch.setattr(rc, "_sh", d)
    s = staging(tmp_path)
    s._start("target")
    res = s.prove(tmp_path, XSS)
    assert res["outcome"] == steps.INCONCLUSIVE and "boom" in res["reason"]
    assert s.prove(tmp_path, HTTP)["outcome"] == steps.REPRODUCED


def test_teardown_removes_the_frontend_before_the_network_and_its_images(tmp_path, docker):
    s = staging(tmp_path)
    s.keys, s.ws = [], None
    s.f.spec = types.SimpleNamespace(repos={"r": types.SimpleNamespace(url="u")})
    s.scope["repo"] = "r"
    s._start("target")
    s.prove(tmp_path, XSS)
    s.teardown()
    names = [" ".join(c) for c in docker.calls]
    assert names.index("docker rm -f rt-c1-web", len(names) - 10) < names.index("docker network rm rt-c1")
    assert "docker rmi -f factory-redteam-web:c1-target" in names


def test_browser_proofs_are_kept_apart_from_the_http_shapes():
    scope = {"browser_proofs": [XSS], "proofs": []}
    op = {"method": "POST", "path": "/api/tasks/{task_id}/comments"}
    assert generate.browser_proofs_for(op, scope) == [XSS]
    assert generate.browser_proofs_for({"method": "GET", "path": "/x"}, scope) == []
    assert generate.browser_proofs_for(None, scope) == [XSS]
    assert generate.browser_proofs_for(op, scope)[0] is not XSS  # a copy: callers fill it in


# ---------------------------------------------------------------------------------------------------- change check


class Stub:
    """A staging whose answers are given: `branch` and `main` map a proof's class to its outcome."""

    def __init__(self, branch: dict, main: dict, browser: bool = True):
        self.branch, self.main, self.browser = branch, main, browser
        self.proved: list[tuple[str, bool]] = []
        self.built = False

    def prepare(self, plants):
        self.built = True

    def prepare_main(self):
        pass

    def recon(self, out, control=False):
        return {"operations": []}

    def prove(self, out, proof, *, control=False, fresh=False):
        self.proved.append((proof["class"], control))
        got = (self.main if control else self.branch).get(proof["class"], steps.BLOCKED)
        return {"outcome": got, "reason": "stub", "control_ok": True}

    def teardown(self):
        pass


def gate(line, tmp_path, stub, changed):
    tree = tmp_path / "tree"
    tree.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=tree, check=True)
    return retest.run(
        line.f, line.con, lambda t, s: stub, "FACT-1", "pilot-tasktracker", tree, tmp_path / "out", 0.0, changed
    )


PAGE = ["frontend/src/components/CommentList.tsx"]


def test_a_change_to_the_pages_alone_runs_the_browser_proofs_and_a_new_xss_stops_it(line, tmp_path):
    stub = Stub({"xss": steps.REPRODUCED}, {"xss": steps.BLOCKED})
    res = gate(line, tmp_path, stub, PAGE)
    # A page change re-runs every page proof (the stored comment proof and the reflected search proof).
    assert len(res.checks) == 2
    assert all((c.klass, c.kind, c.verdict, c.severity) == ("xss", "changed", "block", "high") for c in res.checks)
    assert ("xss", True) in stub.proved  # main was asked, so the change is to blame
    assert all(
        "runs as script" in ev["output_tail"] and "{payload}" not in ev["output_tail"] for ev in res.evidence()
    )


def test_a_harmless_change_to_the_pages_passes(line, tmp_path):
    res = gate(line, tmp_path, Stub({}, {}), PAGE)
    assert [c.verdict for c in res.checks] == ["pass", "pass"]


def test_an_xss_main_already_has_is_advice(line, tmp_path):
    res = gate(line, tmp_path, Stub({"xss": steps.REPRODUCED}, {"xss": steps.REPRODUCED}), PAGE)
    assert [c.verdict for c in res.checks] == ["advice", "advice"]


def test_a_change_outside_the_pages_and_routes_builds_nothing(line, tmp_path):
    stub = Stub({}, {})
    assert gate(line, tmp_path, stub, ["README.md"]).checks == [] and not stub.built


def test_a_staging_with_no_browser_counts_the_page_proofs_as_not_tried(line, tmp_path):
    res = gate(line, tmp_path, Stub({}, {}, browser=False), PAGE)
    assert res.checks == [] and res.pages_not_tried == 2 and res.not_tried == 0
    assert "2 page checks did not run" in report.security_checks_line(res.summary())


def test_a_page_check_is_reported_as_one_and_not_as_a_route_that_refuses_access(line, tmp_path):
    # No route was reached and no access check ran: the public line must not claim a route refused anyone.
    for got, word in ((steps.BLOCKED, "pass: 2 of 2 page checks"), (steps.REPRODUCED, "FAIL: 0 of 2 page checks")):
        res = gate(line, tmp_path, Stub({"xss": got}, {"xss": steps.BLOCKED}), PAGE)
        text = report.security_checks_line(res.summary())
        assert text.startswith(word) and "show user text without running it" in text, text
        assert "routes this change can reach" not in text and "another person's record" not in text
        assert res.summary()["changed_routes"] == 0


def test_the_build_line_sends_a_frontend_only_change_back_when_its_page_runs_a_script(build_line):
    from test_build import SUB, dev, drive_to_implement
    from test_security_changed import AGAIN
    from test_security_loop import checks

    first = dev(SUB)
    first["edits"] = [*first["edits"], {"action": "write", "path": PAGE[0], "content": "export const x = 1;\n"}]
    line = build_line({("dev", "implement"): [first, AGAIN]})
    seq = [Stub({"xss": steps.REPRODUCED}, {"xss": steps.BLOCKED}), Stub({}, {})]  # the rework fixes the page
    line.orch.security_staging = lambda tree, scope, name: seq.pop(0) if len(seq) > 1 else seq[0]
    key = drive_to_implement(line)
    for _ in range(2):
        line.tick()
    got = [(c["kind"], c["outcome"], c["verdict"]) for c in checks(line, key) if c["op"] == XSS["op"]]
    assert got[0] == ("changed", steps.REPRODUCED, "block") and got[-1][2] == "pass"
    assert ("verify", "implement") in line.transitions(key) and line.state(key) == "awaiting-review"


def test_a_campaign_runs_a_routes_browser_proofs_when_its_staging_has_a_browser(line):
    from test_phase7 import campaign

    class Staged(rc.LocalStaging):
        browser = True

        def recon(self, out, control=False):
            return {"operations": [{"method": "POST", "path": XSS["op"].split()[1], "params": ["task_id"]}],
                    "requests": 0}

        def prove(self, out, proof, *, control=False, fresh=False):
            ran.append(proof)
            return {"outcome": steps.BLOCKED, "reason": "stub", "control_ok": True, "requests": 1}

    ran: list[dict] = []
    res = campaign(line, Staged("http://stub"), plants=(), file=False)
    assert any(p.get("view") for p in ran), [p["class"] for p in ran]
    assert not any("browser proofs" in g for g in res["gaps"])


def test_the_page_check_can_be_turned_off(line, tmp_path):
    line.f.spec.security.changed_routes = False
    stub = Stub({}, {})
    assert gate(line, tmp_path, stub, PAGE).checks == [] and not stub.built
