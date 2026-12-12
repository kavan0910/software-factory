"""Phase 6 (demo readiness): the isolated demo instance. FACTORY_INSTANCE relocates state, runs and work, its
overlay points the repo at a bare copy, PRs go to a file-backed local host, and `demo merge` really merges."""

import json
import subprocess

from test_build import SUB, dev

from swfactory import db, demo
from swfactory.config import load_factory
from swfactory.githost import FileGitHost, make_githost
from swfactory.harness.fake import FakeHarness
from swfactory.orchestrator import Orchestrator
from swfactory.runner import LocalRunner
from swfactory.tracker import make_tracker


def test_demo_instance_is_isolated_and_merges_into_its_own_origin(factory_root, tmp_path, monkeypatch):
    source = json.loads(json.dumps(str(load_factory(factory_root).spec.repos["pilot-tasktracker"].url)))
    inst = tmp_path / "demo"
    monkeypatch.setenv("FACTORY_INSTANCE", str(inst))
    demo.init(inst, source)
    f = load_factory(factory_root)
    assert f.spec.paths.state_db == str(inst / "factory.db") and f.spec.githost.kind == "local"
    assert f.spec.repos["pilot-tasktracker"].url == str(inst / "origin.git")
    assert f.charters["sentry-clean"].enabled  # turned on by the overlay, not by editing the charter
    assert isinstance(make_githost(f), FileGitHost)
    con = db.connect(f.path(f.spec.paths.state_db))
    orch = Orchestrator(f, con, make_tracker(f), FakeHarness({("dev", "implement"): [dev(SUB)]}), runner=LocalRunner())
    d = demo.Driver(orch, log=lambda *_: None)
    key = orch.tracker.create(
        "FACT", "Add a subtract helper", "We need sub(a, b).", "alice", "Story", assignee=f.spec.tracker.bot
    ).key
    assert d.to(key, ("awaiting-review",)) == "awaiting-review"
    prs = json.loads((inst / "githost.json").read_text())["prs"]
    assert prs["1"]["state"] == "OPEN"
    assert demo.merge(f, con, key)["ok"]
    log = subprocess.run(
        ["git", "log", "--oneline", "-1", "main"], cwd=inst / "origin.git", capture_output=True, text=True
    ).stdout
    assert f"Merge {key}" in log
    assert d.to(key, ("monitor", "deploy", "escalated"), answer=False) in ("monitor", "deploy", "escalated")
    # nothing reached the source repo
    src_log = subprocess.run(["git", "log", "--oneline", "main"], cwd=source, capture_output=True, text=True).stdout
    assert "Merge" not in src_log
