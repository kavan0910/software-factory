"""What the red team proves goes to a private issue repo, and never to a public one."""

from swf_security import campaign as rt
from test_github_issues import gh, tracker  # noqa: F401 - gh is a fixture
from test_phase7 import campaign, targets  # noqa: F401 - a fixture


def test_the_red_team_does_not_publish_an_exploit(line, targets, gh):  # noqa: F811
    gh.issue(1)
    line.tracker, line.f.spec.tracker.projects = tracker(gh, login=""), ["PAY"]
    staging = rt.LocalStaging(targets["planted"], control=targets["clean"])
    gh.private = False
    [found] = campaign(line, staging, plants=())["findings"]
    assert found["ticket"] is None and "public" in found["not_filed"] and len(gh.issues) == 1
    assert any("not filed" in title for title, _ in line.notes)


def test_a_private_repo_gets_the_red_teams_bug(line, targets, gh):  # noqa: F811
    gh.issue(1)
    line.tracker, line.f.spec.tracker.projects = tracker(gh, login=""), ["PAY"]
    staging = rt.LocalStaging(targets["planted"], control=targets["clean"])
    [found] = campaign(line, staging, plants=())["findings"]
    assert found["ticket"] == "PAY-2"
