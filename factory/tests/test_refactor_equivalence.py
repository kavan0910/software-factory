"""What the clean-up must keep true: faster paths that give the same answers as the plain ones they replaced."""

from __future__ import annotations

import random
from difflib import SequenceMatcher

import pytest
import yaml
from fastapi.testclient import TestClient

from swfactory import config, db, guardrails, scoring, workspace
from swfactory.console.app import STATIC, create_app
from swfactory.workspace import Workspace, WorkspaceError, _git


def test_per_ticket_reads_use_an_index_and_keep_id_order():
    con = db.connect(":memory:")
    for i in range(40):
        db.event(con, f"T-{i % 3}", "x", float(-i))
    for table in ("events", "runs", "transitions", "posted"):
        plan = con.execute(f"EXPLAIN QUERY PLAN SELECT * FROM {table} WHERE ticket = 'T-1'").fetchone()["detail"]
        assert f"{table}_ticket" in plan
    ids = [r["id"] for r in con.execute("SELECT id FROM events WHERE ticket = 'T-1'")]
    assert ids == sorted(ids) and len(ids) == 13


def test_a_failed_transaction_leaves_nothing_behind():
    con = db.connect(":memory:")
    with pytest.raises(KeyboardInterrupt), db.transaction(con):
        db.set_control(con, "k", "v")
        raise KeyboardInterrupt
    assert db.get_control(con, "k") == "" and not con.in_transaction


def test_similar_decides_as_the_full_ratio_does():
    r = random.Random(1)
    base = "self.assertEqual(add(1, 2), 3) and more of the same"
    for _ in range(400):
        other = "".join(c if r.random() > r.choice([0.01, 0.04, 0.3]) else r.choice("abc ") for c in base)
        assert scoring._similar(base, other) == (SequenceMatcher(None, base, other).ratio() >= 0.92)


def test_masking_spans_are_sorted_and_never_overlap():
    text = "bob@x.io https://u:p@h.io/x +1 415 555 0133, 10.0.0.12 " * 30
    spans = guardrails.Masker().find(text)
    assert spans and all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False))


def test_a_yaml_mistake_still_names_the_file_and_line(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: 1\nb: [1")
    with pytest.raises(yaml.YAMLError, match=r"bad\.yaml.*line 2"):
        config._yaml(bad)


@pytest.fixture
def tree(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "a.txt").write_text("one\n")
    _git(origin, "add", "-A")
    _git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
    ws = Workspace(tmp_path / "ws")
    return ws, str(origin), ws.checkout("FACT-1", str(origin), "main")


def test_a_snapshot_is_what_the_three_separate_calls_say(tree):
    ws, _, path = tree
    base = _git(path, "rev-parse", "HEAD").strip()
    (path / "a.txt").write_text("two\n")
    (path / "né w.txt").write_text("new\n")
    ws.commit(path, "part one")
    (path / "b.txt").write_text("b\n")
    got = ws.snapshot(path, base)
    assert got == (ws.diff(path), ws.changed_files(path), ws.diff_from(path, base)) and got[1] == ["b.txt"]


def test_the_trusted_git_dir_is_decided_by_content_not_by_name(tree):
    ws, url, path = tree
    ten = ws.checkout("FACT-10", url, "main")  # its name starts with the other's
    one = workspace.trusted_gitdir(path)
    assert workspace.trusted_gitdir(ten) != one
    odd = one.rename(one.parent / "renamed")  # not under the name git would give it: still found
    assert workspace.trusted_gitdir(path) == odd
    (odd / "gitdir").write_text("/somewhere/else/.git\n")
    with pytest.raises(WorkspaceError, match="no trusted git dir"):
        workspace.trusted_gitdir(path)


def test_hashed_assets_are_cached_for_good_and_pages_are_not(factory_root):
    api = TestClient(create_app(factory_root))
    asset = next((STATIC / "assets").glob("index-*.js")).name
    assert "immutable" in api.get(f"/assets/{asset}").headers["cache-control"]
    assert api.get("/").headers["cache-control"] == "no-cache"
    assert "cache-control" not in api.get("/assets/nope.js").headers
