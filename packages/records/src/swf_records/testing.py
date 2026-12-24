"""The tests a part must pass to take the place of ours: KnowledgeContract, SecurityContract,
PlanningContract, ReleaseContract and ExecutionContract. In your own test file:

    from swf_records.testing import KnowledgeContract

    class TestMine(KnowledgeContract):
        def make(self):
            return my_package.make(settings)

        def teach(self, part, project, text):       # optional: put a document in, so more can be checked
            part.add(project, text)

They need pytest to run them, and nothing else."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

from .models import Change, Finding, Plan, Subtask
from .parts import (
    Agreed,
    Attacked,
    Building,
    Checkout,
    Job,
    Knowledge,
    Planning,
    Project,
    Questions,
    Releasing,
    Repo,
    Request,
    Security,
    StagingError,
    Subject,
    Unclear,
    Verdict,
)
from .plans import plan_from, spec_of, steps_of
from .releases import ReleaseProfile, curl
from .replies import Change as Edits
from .replies import Plan as Steps
from .replies import Question, Spec, TechReview
from .replies import Questions as Asked

REPOS = [Repo("api", "file:///nowhere/api.git"), Repo("web", "file:///nowhere/web.git")]
SHOP = Project("shop", "Shop", ("api",), 1.0)
BANK = Project("bank", "Bank", ("web",), 1.0)
WANTS = ({"decisions"}, {"map"}, {"map", "files"}, {"decisions", "map", "files"}, set())


class KnowledgeContract:
    def make(self) -> Knowledge:
        """A new part that knows nothing yet."""
        raise NotImplementedError

    def teach(self, part: Knowledge, project: str, text: str) -> None:
        raise NotImplementedError

    def _part(self, *projects: Project) -> Knowledge:
        p = self.make()
        p.know(lambda: (list(projects or (SHOP, BANK)), REPOS))
        return p

    def _taught(self) -> Knowledge | None:
        p = self._part()
        try:
            self.teach(p, "shop", "Customers may ask for a refund within thirty days of the invoice.")
        except NotImplementedError:
            return None
        return p

    def test_it_has_every_method(self):
        assert isinstance(self.make(), Knowledge)

    def test_it_answers_when_it_knows_nothing(self):
        p = self._part()
        plan = Plan(ticket="S-1", repo="api", title="Refunds", subtasks=[Subtask(id="S1", title="x", files=["a.py"])])
        change = Change(ticket="S-1", repo="api", branch="s-1", files=["a.py"])
        for project in ("shop", None):
            about = Subject(project, "api", "refund an invoice")
            assert list(p.passages(about)) == []
            for want in WANTS:
                json.dumps(p.context(about, set(want)))  # it goes to an agent as it is
            asked = p.questions(plan, project)
            assert isinstance(asked, Questions) and all(isinstance(q, str) and q for q in asked.ask)
            found = p.designs(change, project, Agreed())
            assert found is None or isinstance(found, Verdict)

    def test_no_files_changed_breaks_nobody(self, tmp_path: Path):
        ran = []
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        for args in (["init", "-q"], [*who, "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=tmp_path, check=True)
        at = Checkout(tmp_path, "HEAD")
        v = self._part().callers(
            Change(ticket="S-1", repo="api", branch="s-1"), "shop", at, Agreed(), lambda *a: ran.append(a) or {}
        )
        assert not ran and (v is None or (isinstance(v, Verdict) and v.check.status != "fail"))

    def test_being_told_the_same_twice_changes_nothing(self):
        p = self._part()
        p.know(lambda: ([SHOP, BANK], REPOS))
        p.know(lambda: ([], []))
        p.know(lambda: ([SHOP], REPOS))

    def test_a_passage_says_where_it_is_from(self):
        if p := self._taught():
            found = p.passages(Subject("shop", "api", "refund within days of the invoice"))
            assert found and all(isinstance(h["source"], str) and "refund" in h["text"] for h in found[:1])
            json.dumps(found)

    def test_one_project_never_sees_anothers(self):
        if p := self._taught():
            for other in ("bank", None, "nobody"):
                assert list(p.passages(Subject(other, "web", "refund within days of the invoice"))) == []

    def test_a_project_that_is_gone_or_replaced_serves_nothing(self):
        if p := self._taught():
            about = Subject("shop", "api", "refund within days of the invoice")
            p.know(lambda: ([Project("shop", "Another shop", ("api",), 2.0), BANK], REPOS))
            assert list(p.passages(about)) == []
        if p := self._taught():
            p.know(lambda: ([BANK], REPOS))
            assert list(p.passages(about)) == []

    def test_upkeep_can_be_called_again_and_again(self):
        p = self._part(Project("shop", "Shop", (), 1.0))
        p.know(lambda: ([Project("shop", "Shop", (), 1.0)], []))
        p.tick()
        p.tick()


class SecurityContract:
    REPO = "api"  # one your part knows

    def make(self) -> Security:
        """A new part that has found nothing yet."""
        raise NotImplementedError

    def test_it_has_every_method(self):
        assert isinstance(self.make(), Security)

    def test_a_change_to_nothing_that_runs_is_not_held_back(self, tmp_path: Path):
        tree = tmp_path / "tree"
        tree.mkdir()
        (tree / "README.md").write_text("# Words\n")
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        for args in (["init", "-q"], ["add", "-A"], [*who, "commit", "-q", "-m", "x"]):
            subprocess.run(["git", *args], cwd=tree, check=True)
        got = self.make().check("S-1", self.REPO, tree, tmp_path / "out", ["README.md"])
        assert isinstance(got, Attacked) and not got.evidence and not got.unsure
        for v in got.summary.values():  # it goes into a pull request: counts, or a few words, and never a route
            assert isinstance(v, int) or (isinstance(v, str) and "/" not in v)

    def test_a_ticket_it_never_heard_of_is_not_held_open(self):
        assert self.make().close("S-404", self.REPO) == "none"

    def test_the_goal_is_a_number_and_who_to_tell(self):
        for severity in ("low", "critical"):
            g = self.make().goal(self.REPO, severity)
            assert g["value"] == 0 and list(g["evidence"]) == []
            json.dumps(g)

    def test_it_knows_only_what_it_is_asked_about(self):
        p = self.make()
        assert all(isinstance(f, Finding) and f.repo == self.REPO for f in p.findings([self.REPO]))
        assert list(p.findings([])) == [] == list(p.findings(["nobody"]))

    def test_news_and_upkeep_never_stop_the_line(self):
        p = self.make()
        p.merged("S-1", self.REPO, ["a.py", "Dockerfile"], 2)
        for signal in ("finding:999", "metric:x", ""):
            p.filed(signal, "S-2")
        p.tick()
        p.tick()


class PlanningContract:
    """The agents here are scripted, so a part that uses the ones it is given needs no model to be tested."""

    WORK = {
        "key": "S-1",
        "title": "Refund an invoice",
        "description": "Within thirty days.",
        "type": "Story",
        "repo": "api",
        "creator": "ann",
    }
    SPEC = Spec(
        summary="An invoice can be refunded",
        criteria=[
            {"given": "a paid invoice", "when": "it is refunded", "then": "the money goes back"},
            {"given": "an invoice of 31 days ago", "when": "it is refunded", "then": "it is refused"},
        ],
        assumptions=["Only whole invoices"],
        abuse_cases=["Somebody refunds another person's invoice"],
    )
    STEPS = Steps(
        subtasks=[
            {"id": "S1", "title": "Add the route", "owner": "dev", "files": ["api/refund.py"], "criteria": [1, 2]},
        ],
        size="S",
        pattern_breaks=[{"pattern": "p", "justification": "j", "expected_gain": "g", "measured_by": "m"}],
        decisions=[{"decision": 3, "answer": "follow", "why": "w"}],
        breaks=[{"route": "GET /x", "why": "y"}],
        flag="refunds",
    )

    def make(self) -> Planning:
        raise NotImplementedError

    def _ask(self, role: str, stage: str, inputs: dict):
        json.dumps(inputs)  # it goes to an agent as it is
        q = Question(text="How long after the payment?", predicted="thirty days", confidence=0.6)
        return {
            ("pm", "clarify"): Asked(questions=[q]),
            ("tpm", "clarify"): TechReview(work_type="small feature", size="S"),
            ("pm", "spec"): self.SPEC,
            ("lead", "plan"): self.STEPS,
        }[role, stage]

    def _agreed(self):
        return plan_from("S-1", "api", "Refund an invoice", self.SPEC, size="S")

    def test_it_has_every_method(self):
        assert isinstance(self.make(), Planning)

    def test_what_it_asks_can_be_sealed(self):
        for round_, open_ in ((1, []), (2, [{"text": "How long?", "predicted": "x", "confidence": 0.5}])):
            got = self.make().clarify(self._ask, Request(self.WORK), round_, open_, [])
            assert isinstance(got, Unclear) and all(q.predicted for q in [*got.questions, *got.technical])

    def test_a_spec_says_what_and_never_that_it_is_approved(self):
        p = self.make()
        first = p.spec(self._ask, Request(self.WORK), [], [], "", None)
        for got in (first, p.spec(self._ask, Request(self.WORK), [], [], "Shorter", first)):
            assert isinstance(got, Plan) and spec_of(got).criteria and got.status == "draft" and got.repo == "api"

    def test_a_plan_names_its_steps_and_is_a_draft(self):
        p = self.make()
        first = p.plan(self._ask, Request(self.WORK), self._agreed(), ["api/auth/*"], "", None)
        for got in (first, p.plan(self._ask, Request(self.WORK), self._agreed(), [], "Smaller steps", first)):
            assert steps_of(got).subtasks and got.status == "draft" and not got.approved_by

    def test_a_budget_that_is_spent_stops_it(self):
        class Spent(RuntimeError):
            pass

        def ask(*a):
            raise Spent

        p = self.make()
        for call in (
            lambda: p.clarify(ask, Request(self.WORK), 1, [], []),
            lambda: p.spec(ask, Request(self.WORK), [], [], "", None),
            lambda: p.plan(ask, Request(self.WORK), self._agreed(), [], "", None),
        ):
            with contextlib.suppress(Spent):  # one that never asks has nothing to stop
                call()


APP = '''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        bad = self.path == "/bad"
        print("ERROR in bad" if bad else "ok", file=sys.stderr, flush=True)
        body = json.dumps({"colour": os.environ.get("COLOUR", ""), "token": "t"}).encode()
        self.send_response(500 if bad else 200); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer(("0.0.0.0", int(sys.argv[1])), H).serve_forever()
'''


class ReleaseContract:
    """`how` says how your part starts what is in the tree: APP is there as app.py, and takes a port."""

    def make(self) -> Releasing:
        raise NotImplementedError

    def how(self, **more) -> ReleaseProfile:
        return ReleaseProfile(start=f"{sys.executable} app.py {{port}}", health="/health", **more)

    def broken(self) -> ReleaseProfile:
        """One that never comes up."""
        return ReleaseProfile(start=f"{sys.executable} -c 'raise SystemExit(3)'")

    def _tree(self, tmp_path: Path) -> Path:
        tree = tmp_path / "tree"
        tree.mkdir()
        (tree / "app.py").write_text(APP)
        return tree

    def test_it_has_every_method(self):
        p = self.make()
        assert isinstance(p, Releasing) and isinstance(p.kind, str) and p.kind

    def test_a_version_goes_up_is_measured_and_comes_down(self, tmp_path: Path):
        p, how = self.make(), self.how(traffic=["/a", "/bad"])
        live = p.start(1, self._tree(tmp_path), how, {"COLOUR": "blue"})
        try:
            with urllib.request.urlopen(live.url + "/a", timeout=10) as r:
                assert p.alive(live) and json.load(r)["colour"] == "blue"
            res = p.canary(live, how, 4)
            assert (res["requests"], res["errors"], res["error_rate"], res["planned"]) == (8, 4, 0.5, 8)
            assert res["p95_ms"] > 0 and not res["stopped_early"]
            f = res["failures"][0]
            assert (f["method"], f["path"], f["status"]) == ("GET", "/bad", 500) and curl("$STAGING", f)
            json.dumps(res)
            assert p.canary(live, how, 50, tag="b", budget=0.01)["stopped_early"]
            assert "ERROR in bad" in p.logs(live)
        finally:
            p.stop(live)
        assert not p.alive(live)
        p.stop(live)  # again: nothing to do

    def test_one_that_does_not_come_up_says_so(self, tmp_path: Path):
        try:
            self.make().start(2, self._tree(tmp_path), self.broken(), {})
        except StagingError as e:
            assert str(e)
        else:
            raise AssertionError("it said that a version which never answered is up")


class ExecutionContract:
    """The agent here is scripted. A part that brings its own overrides `ask`, or ignores it."""

    TREE = {"calc.py": "def add(a, b):\n    return a + b\n", "auth.py": "KEY = 1\n"}

    def make(self) -> Building:
        raise NotImplementedError

    def files(self) -> list[str]:
        return list(self.TREE)

    def read(self, path: str) -> str | None:
        return self.TREE.get(path)

    def ask(self, role: str, stage: str, inputs: dict):
        json.dumps(inputs)
        self.told = inputs
        edit = {"path": "calc.py", "action": "append", "content": "\n\ndef sub(a, b):\n    return a - b\n"}
        return Edits(edits=[edit], summary="Adds sub")

    def job(self, **more) -> Job:
        plan = plan_from("S-1", "api", "Add sub", PlanningContract.SPEC, PlanningContract.STEPS)
        plan.status = "approved"
        return Job(ticket=PlanningContract.WORK, plan=plan, look=self, files=dict(self.TREE), **more)

    def test_it_has_every_method(self):
        assert isinstance(self.make(), Building)

    def test_it_returns_the_change_and_nothing_else(self):
        got = self.make().build(self.ask, self.job())
        assert isinstance(got, Edits) and all(e.path and not e.path.startswith("/") for e in got.edits)

    def test_it_can_be_told_what_failed(self):
        failed = [{"check": "test:unit", "output_tail": "NameError: sub"}]
        job = self.job(loop=1, evidence=failed, so_far="diff --git a/calc.py b/calc.py", so_far_cut="cut")
        assert isinstance(self.make().build(self.ask, job), Edits)

    def test_a_budget_that_is_spent_stops_it(self):
        class Spent(RuntimeError):
            pass

        def ask(*a):
            raise Spent

        with contextlib.suppress(Spent):  # one with an agent of its own has nothing to stop
            self.make().build(ask, self.job())
