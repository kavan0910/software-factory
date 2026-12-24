"""The tests a part must pass to take the place of ours: KnowledgeContract and SecurityContract. In your own test file:

    from swf_records.testing import KnowledgeContract

    class TestMine(KnowledgeContract):
        def make(self):
            return my_package.make(settings)

        def teach(self, part, project, text):       # optional: put a document in, so more can be checked
            part.add(project, text)

They need pytest to run them, and nothing else."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .models import Change, Finding, Plan, Subtask
from .parts import (
    Agreed,
    Attacked,
    Checkout,
    Knowledge,
    Project,
    Questions,
    Repo,
    Security,
    Subject,
    Verdict,
)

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
