"""The Changes tab (a ticket's diff as data) and the repo readiness check."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import yaml
from conftest import Line, make_origin
from fastapi.testclient import TestClient
from test_build import SUB, dev, drive_to_implement
from test_projects import H

from swfactory import changes, cli, db, readiness
from swfactory.config import load_factory
from swfactory.console.app import create_app
from swfactory.profile import parse_profile

PATCH = """ a.py | 2 +-
diff --git a/a.py b/a.py
index 1..2 100644
--- a/a.py
+++ b/a.py
@@ -3,3 +3,3 @@ def f():
 keep
-old
+new
 end
\\ No newline at end of file
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
--- a/gone.txt
+++ /dev/null
@@ -1 +0,0 @@
--- not a header
diff --git a/x/old name.md b/x/new name.md
similarity index 100%
rename from x/old name.md
rename to x/new name.md
diff --git a/i.png b/i.png
new file mode 100644
Binary files /dev/null and b/i.png differ
"""


def test_a_patch_becomes_files_with_numbered_lines():
    d = changes.parse(PATCH)
    a, gone, moved, img = d["files"]
    assert a["path"] == "a.py" and a["hunks"][0]["heading"] == "def f():"
    rows = [[" ", 3, 3, "keep"], ["-", 4, None, "old"], ["+", None, 4, "new"], [" ", 5, 5, "end"]]
    assert a["hunks"][0]["lines"] == rows
    assert gone["status"] == "deleted" and gone["path"] == "gone.txt" and gone["removed"] == 1  # content, not a header
    assert (moved["status"], moved["old_path"], moved["path"]) == ("renamed", "x/old name.md", "x/new name.md")
    assert img["binary"] and img["status"] == "added"
    assert (d["added"], d["removed"]) == (1, 2)
    assert changes.parse("")["files"] == []


def test_lines_over_the_limit_are_counted_not_lost():
    body = "".join(f"+{i}\n" for i in range(changes.MAX_LINES_PER_FILE + 7))
    head = "diff --git a/b b/b\nnew file mode 100644\n--- /dev/null\n+++ b/b\n@@ -0,0 +1,9 @@\n"
    f = changes.parse(head + body)["files"][0]
    assert f["hidden_lines"] == 7 and f["added"] == changes.MAX_LINES_PER_FILE + 7


def file_state(line: Line) -> None:
    con = db.connect(line.f.path(line.f.spec.paths.state_db))
    line.con.backup(con)
    con.close()


def test_the_console_serves_the_whole_branch_even_after_a_review_round(factory_root):
    more = {"edits": [{"path": "calc/more.py", "action": "write", "content": "X = 1\n"}]}
    line = Line(factory_root, {("dev", "implement"): [dev(SUB), {**dev(SUB), **more}]}, hold=())
    key = drive_to_implement(line)
    pr = line.orch.ticket(key).flags["pr"]["number"]
    line.githost.prs[pr].update(review="CHANGES_REQUESTED", comments=["Add X too."])
    for _ in range(3):
        line.tick()
    file_state(line)
    app = TestClient(create_app(factory_root))
    paths = [f["path"] for f in app.get(f"/api/tickets/{key}/changes").json()["files"]]
    assert {"calc/__init__.py", "tests/test_sub.py", "calc/more.py"} <= set(paths)
    assert app.get("/api/tickets/NOPE-1/changes").status_code == 404


# ------------------------------------------------------------------ readiness


def origin_of(tmp: Path, files: dict[str, str]) -> str:
    src, bare = tmp / "src", tmp / "bare.git"
    for rel, body in files.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(body)
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    for cmd in (["init", "-q", "-b", "main"], [*who, "add", "-A"], [*who, "commit", "-q", "-m", "i"]):
        subprocess.run(["git", *cmd], cwd=src, check=True, capture_output=True)
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], check=True, capture_output=True)
    return str(bare)


def by_id(r: dict) -> dict:
    return {i["id"]: i for i in r["items"]}


def test_a_prepared_repo_shows_only_its_real_gaps(tmp_path):
    r = readiness.check(readiness.Tree(tmp_path / "store", str(make_origin(tmp_path)), "main"))
    assert r["level"] == "gaps" and r["suggested_profile"] is None
    assert {k for k, i in by_id(r).items() if not i["ok"]} == {"lint", "ci", "readme"}
    assert by_id(r)["ci"]["ticket"] and not by_id(r)["lint"]["ticket"]  # no agent may write .factory/


def test_a_bare_repo_is_blocked_and_gets_a_profile_that_parses(tmp_path):
    url = origin_of(
        tmp_path,
        {
            "backend/pyproject.toml": "[project]\nname='x'\n[dependency-groups]\ndev=['pytest','ruff']\n",
            "backend/uv.lock": "",
            "backend/tests/conftest.py": "",
            "web/package.json": json.dumps({"scripts": {"test": "vitest", "lint": "eslint ."}}),
            "tool/package.json": json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}),
        },
    )
    r = readiness.check(readiness.Tree(tmp_path / "store", url, "main"))
    assert r["level"] == "blocked" and not any(i["ticket"] for i in r["items"])
    assert "web/package.json" in by_id(r)["lockfile"]["why"]
    p = parse_profile(r["suggested_profile"])
    assert p.commands.install["backend"] == "uv sync --directory backend"
    assert p.commands.test == {"backend": "uv run --directory backend pytest", "web": "npm --prefix web test"}
    assert p.fixtures() == ["backend/tests/conftest.py"]


def test_a_broken_profile_or_a_missing_repo_is_an_answer_not_a_crash(tmp_path, factory_root):
    url = origin_of(tmp_path / "x", {".factory/profile.yaml": "name: [oops\n"})
    r = readiness.check(readiness.Tree(tmp_path / "store", url, "main"))
    assert r["level"] == "blocked" and "can't be read" in by_id(r)["profile"]["why"]
    f = load_factory(factory_root)
    f.spec.repos["pilot-tasktracker"].url = str(tmp_path / "nowhere.git")
    con = db.connect(":memory:")
    r = readiness.run(f, con, "pilot-tasktracker")
    assert r["level"] == "unknown" and "can't read this repo" in r["error"]
    assert readiness.last(con, "pilot-tasktracker") == r


def test_the_project_page_checks_and_remembers(factory_root):
    app = TestClient(create_app(factory_root))
    url = "/api/projects/default/readiness"
    assert app.get(url).json() == [{"repo": "pilot-tasktracker", "result": None}]
    done = app.post(url, json={}, headers=H)
    assert done.status_code == 200, done.text
    assert done.json()[0]["result"]["level"] == "gaps" and app.get(url).json() == done.json()


def test_factory_ready_prints_the_gaps_and_fails_only_when_blocked(factory_root, tmp_path, capsys):
    assert cli.main(["--root", str(factory_root), "ready"]) == 0
    assert "ready, with gaps" in capsys.readouterr().out
    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["repos"]["pilot-tasktracker"]["url"] = origin_of(tmp_path / "y", {"a.txt": "hi"})
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    assert cli.main(["--root", str(factory_root), "ready", "pilot-tasktracker"]) == 1
    assert "NOT READY" in capsys.readouterr().out
