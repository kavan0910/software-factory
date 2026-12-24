"""Who may read and change the system map and the decisions: the console, the CLI and the MCP server, which is started
for real over stdio against a folder that has nothing of the factory but factory.yaml."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time

import pytest
import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from swf_knowledge import decisions as D
from swf_knowledge import documents
from swf_knowledge import system_map as SM
from swf_knowledge.detect import Facts
from swf_knowledge.paths import Call, Route
from test_projects import H, world  # noqa: F401 - a fixture: accounts and roles in two projects

from swfactory import cli, db, knowledge_part, projects
from swfactory.config import RagSpec, load_factory

NEW = {
    "title": "Reads skip the store", "context": "Handlers query the table themselves.", "temporary": True,
    "target": "Go through the store.", "review_when": "the store is live", "paths": ["app/**"],
}  # fmt: skip


def fill(con) -> None:
    """`api` is in both projects, `web` only in alpha, `zebra` only in beta."""
    SM.save(con, "api", "a" * 40, Facts(routes=[Route("GET", "/api/me", "a.py", 3)]), ["a.py"], 1.0)
    SM.save(con, "web", "b" * 40, Facts(calls=[Call("GET", "/api/me", "w.ts", 4)]), [], 1.0)
    SM.save(con, "zebra", "c" * 40, Facts(calls=[Call("GET", "/api/me", "z.ts", 5)]), [], 1.0)


# ------------------------------------------------------------------------------------------------ the console


def test_the_console_keeps_to_the_project_and_its_roles(world):  # noqa: F811
    con = world["con"]
    con.execute("DELETE FROM project_repos")
    for p, r in (("alpha", "api"), ("alpha", "web"), ("beta", "api"), ("beta", "zebra")):
        con.execute("INSERT INTO project_repos (project, repo, position) VALUES (?, ?, 0)", (p, r))
    kcon = knowledge_part.builtin(load_factory(world["root"]), con).con
    fill(kcon)
    alice, bob, carol = world["alice"], world["bob"], world["carol"]  # operator, viewer elsewhere, manager
    seen = alice.get("/api/projects/alpha/system")
    assert {c["repo"] for c in seen.json()["components"]} == {"api", "web"}
    assert "zebra" not in seen.text and SM.OUTSIDE in seen.text and "z.ts" not in seen.text
    url = "/api/projects/alpha/decisions"
    for path in ("/api/projects/alpha/system", url):
        assert bob.get(path).status_code == 404
    assert bob.post(url, json=NEW, headers=H).status_code == 404
    assert bob.post("/api/projects/beta/decisions", json=NEW, headers=H).status_code == 403  # only a viewer there

    made = alice.post(url, json=NEW, headers=H).json()
    assert made["status"] == "proposed" and made["proposed_by"] == "alice@example.com"
    one = f"{url}/{made['id']}"
    assert alice.post(f"{one}/activate", headers=H).status_code == 403
    elsewhere = f"/api/projects/beta/decisions/{made['id']}/activate"
    assert world["admin"].post(elsewhere, headers=H).status_code == 404  # not a decision of that project
    assert carol.post(f"{one}/activate", headers=H).json()["decided_by"] == "carol@example.com"
    assert carol.post(f"{one}/activate", headers=H).status_code == 409
    assert alice.post(f"{one}/retire", json={"why": "x"}, headers=H).status_code == 403
    assert carol.post(f"{one}/retire", json={"why": "Moved"}, headers=H).json()["closed_why"] == "Moved"
    bad = alice.post(url, json={**NEW, "repo": "zebra"}, headers=H)
    assert bad.status_code == 400
    assert alice.post("/api/projects/alpha/system/refresh", headers=H).json() == {"asked": True}
    assert set(db.get_control(kcon, SM.WANTED).split(",")) == {"api", "web"}


# ------------------------------------------------------------------------------------------------ the command line


def test_the_command_line(factory_root, capsys):
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    projects.seed_default(con, f.spec)
    run = lambda *a: cli.main(["--root", str(factory_root), *a])  # noqa: E731
    assert not run("map", "--refresh")
    out = capsys.readouterr().out
    assert "pilot-tasktracker (" in out and "http.server are not read" in out
    run("map", "--who", "GET /api/x")
    assert json.loads(capsys.readouterr().out)["callers"] == []
    run("decision", "add", "--title", "Reads skip the store", "--context", "Handlers query the table.",
        "--target", "Use the store", "--review-by", "2020-01-01", "--path", "calc/**")  # fmt: skip
    run("decision", "activate", "1")
    capsys.readouterr()
    run("decision")
    assert "active, OVERDUE" in capsys.readouterr().out
    run("decision", "retire", "1", "--why", "done")
    with pytest.raises(SystemExit):
        run("decision", "activate", "1")


# ------------------------------------------------------------------------------------------------ MCP


@pytest.fixture
def bare(tmp_path):
    """factory.yaml and an empty database: no agents, no blueprint, no tracker, no ticket."""
    root = tmp_path / "bare"
    root.mkdir()
    spec = yaml.safe_load((cli.Path(__file__).parents[1] / "factory.yaml").read_text())
    (root / "factory.yaml").write_text(yaml.safe_dump(spec))
    return root


def ask(root, project, *calls) -> list:
    """Start the real command and call its tools: [answer, ...]; a call of None lists the tools."""

    async def go():
        args = ["-m", "swfactory.cli", "--root", str(root), "knowledge-mcp", "--project", project]
        async with (
            stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (r, w),
            ClientSession(r, w) as s,
        ):
            await s.initialize()
            out = []
            for c in calls:
                if c is None:
                    out.append({t.name for t in (await s.list_tools()).tools})
                else:
                    out.append(json.loads((await s.call_tool(c[0], c[1])).content[0].text))
            return out

    return asyncio.run(asyncio.wait_for(go(), 60))


def test_the_mcp_server_runs_on_a_bare_factory(bare):
    tools, answer = ask(bare, "alpha", None, ("system_map", {}))
    assert tools == {"search_documents", "system_map", "who_uses_route", "decisions", "propose_decision"}
    assert "no project 'alpha'" in answer["error"]


def test_the_mcp_server_keeps_to_its_project_and_can_only_propose(bare):
    spec = yaml.safe_load((bare / "factory.yaml").read_text())
    con = db.connect(bare / spec["paths"]["state_db"])
    known = {"api", "web", "zebra"}
    projects.create_project(con, "Alpha", "AAA", repos=["api", "web"], known_repos=known)
    projects.create_project(con, "Beta", "BBB", repos=["api", "zebra"], known_repos=known)
    con = knowledge_part.builtin(cli._settings_only(bare), con).con
    fill(con)
    other = D.propose(con, "beta", title="Zebra plan", context="A zebra decision", by="x", now=time.time())
    D.activate(con, "beta", other["id"], "x", time.time())
    store = documents.Store(con, documents.make_embedder("hash"), RagSpec())
    store.add("refunds.md", b"# Refunds\n\nA refund is paid back within five days.", project="alpha")
    store.add("zebra.md", b"# Refunds\n\nA zebra refund takes ninety days.", project="beta")
    store.add("house.md", b"# Refunds\n\nEvery refund needs a receipt.", project="beta", shared=True)
    docs, whole, who, none, made, active = ask(
        bare, "alpha", ("search_documents", {"query": "refunds"}), ("system_map", {}),
        ("who_uses_route", {"route": "GET /api/me"}), ("decisions", {"status": ""}), ("propose_decision", NEW),
        ("decisions", {}),
    )  # fmt: skip
    assert {p["source"] for p in docs["passages"]} == {"refunds.md", "house.md"}  # its own and the shared one
    assert {c["repo"] for c in whole["components"]} == {"api", "web"}
    assert {u["caller"] for u in who["callers"]} == {"web", SM.OUTSIDE}
    assert none == {"decisions": []} and active == {"decisions": []}
    assert made["status"] == "proposed" and made["project"] == "alpha"
    assert "zebra" not in json.dumps([docs, whole, who, none, made]).lower()


def test_the_mcp_server_needs_none_of_the_line():
    code = (
        "import sys, swf_knowledge.mcp\n"
        "bad = [m for m in sys.modules if m.startswith(('swfactory.orchestrator', 'swfactory.tracker',"
        " 'swfactory.build', 'swfactory.runner'))]\n"
        "sys.exit(str(bad) if bad else 0)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
