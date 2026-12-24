"""The part on its own: what it knows of projects, the map, and the command line and MCP server with no factory."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from swf_knowledge import Knowledge, cli, confluence, decisions, tables
from swf_knowledge import system_map as SM
from swf_knowledge.detect import Facts
from swf_knowledge.paths import Call, Route
from swf_records import load
from swf_records.parts import Project, Repo
from swf_records.testing import KnowledgeContract


def test_the_same_address_in_an_unrelated_project_is_not_a_caller():
    con = tables.connect(":memory:")
    for name, facts in {
        "api": Facts(routes=[Route("GET", "/api/me", "a.py")]),
        "web": Facts(calls=[Call("GET", "/api/me", "w.ts")]),
        "other-api": Facts(routes=[Route("GET", "/api/me", "o.py")]),
        "other-web": Facts(calls=[Call("GET", "/api/me", "p.ts")]),
    }.items():  # fmt: skip
        SM.save(con, name, "a" * 40, facts, [], 1.0)
    pairs = {"p0": ("api", "web"), "p1": ("other-api", "other-web")}
    tables.know(con, lambda: ([Project(p, p, r, 1) for p, r in pairs.items()], []))
    assert [u["caller"] for u in SM.Scope(con, "p0").uses()] == ["web"]


# ------------------------------------------------------------------------------------------------ as any factory's part


class TestOurs(KnowledgeContract):
    @pytest.fixture(autouse=True)
    def _where(self, tmp_path):
        self.tmp = tmp_path

    def make(self):
        return Knowledge(tables.connect(":memory:"), stores=self.tmp / "maps")

    def teach(self, part, project, text):
        part.documents().add("said.md", text.encode(), project=project)


def shop(born=1.0, repos=("api",)):
    return lambda: ([Project("shop", "Shop", repos, born)], [Repo("api", "file:///nowhere.git")])


def test_what_a_deleted_or_replaced_project_had(tmp_path):
    k = Knowledge(tables.connect(":memory:"), stores=tmp_path)
    k.know(shop())
    store = k.documents()
    store.add("mine.md", b"# Mine\n\nuploaded by a person", project="shop")
    store.put_page("shop", "confluence", "7", 1, "Page", "https://x", b"<p>wiki words</p>")
    confluence.link(k.con, "shop", "ENG")
    decisions.propose(k.con, "shop", title="Poll for now", context="It asks again and again.", by="ann", now=1.0)
    k.know(shop(born=2.0))  # deleted, and a new one made with the same id, between two looks
    assert [d["name"] for d in store.unassigned()] == ["mine.md"] and store.docs("shop") == []
    assert not decisions.listed(k.con, "shop", 1.0) and k.space("shop")["space"] is None


def test_an_older_answer_never_replaces_a_newer_one():
    """Two processes look at once. The one that gets the lock last asks again, so it copies what is true by then."""
    con, answers = tables.connect(":memory:"), [shop(repos=()), shop(repos=("api",))]
    tables.know(con, lambda: answers.pop(0)())
    assert tables.repos_of(con, "shop") == ["api"] and answers == []
    assert not tables.know(con, shop(repos=("api",)))  # nothing new: nothing written


# ------------------------------------------------------------------------------------------------ with no factory


@pytest.fixture
def home(tmp_path):
    src = tmp_path / "api"
    src.mkdir()
    (src / "main.py").write_text("from fastapi import FastAPI\na = FastAPI()\n@a.get('/api/orders')\ndef o(): ...\n")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"]):  # fmt: skip
        subprocess.run(["git", *args], cwd=src, check=True)
    at = tmp_path / "kb"
    assert cli.main(["--home", str(at), "init"]) == 0
    (at / "knowledge.yaml").write_text(
        f"projects:\n  shop: {{repos: {{api: '{src}'}}}}\n  bank: {{name: The bank}}\n"
    )
    return at


def run(capsys, home, *args) -> tuple[int, str]:
    code = cli.main(["--home", str(home), *args])
    said = capsys.readouterr()
    return code, said.out + said.err


def test_the_command_line_needs_no_factory(home, tmp_path, capsys):
    kb = lambda *a: run(capsys, home, *a)  # noqa: E731
    (tmp_path / "refunds.md").write_text("# Refunds\n\nA refund is paid back within five days.")
    assert kb("init")[0] == 2  # never over what is there
    assert "knowledge.db*" in (home / ".gitignore").read_text()
    assert "GET /api/orders" in kb("map", "--project", "shop", "--refresh")[1]
    assert kb("kb", "add", str(tmp_path / "refunds.md"), "--project", "shop")[0] == 0
    assert "five days" in kb("kb", "search", "refund paid back", "--project", "shop")[1]
    assert "five days" not in kb("kb", "search", "refund paid back", "--project", "bank")[1]
    kb("decision", "--project", "shop", "add", "--title", "Poll for now", "--context", "It asks again and again.")
    assert "is active" in kb("decision", "--project", "shop", "activate", "1")[1]
    for kind in ("component", "decision"):
        [one] = json.loads(kb("records", kind, "--project", "shop")[1])
        assert load(one, kind)
    assert kb("map", "--project", "nope")[0] == 2
    assert run(capsys, tmp_path / "empty", "map") == (2, f"knowledge: there is no {tmp_path}/empty/knowledge.yaml: "
                                                         "run `knowledge init`\n")  # fmt: skip


def test_a_project_taken_out_of_the_file_is_served_to_nobody(home, tmp_path, capsys):
    (tmp_path / "r.md").write_text("# Refunds\n\nA refund is paid back within five days.")
    run(capsys, home, "kb", "add", str(tmp_path / "r.md"), "--project", "shop")
    (home / "knowledge.yaml").write_text("projects: {bank: {}}\n")
    assert "five days" not in run(capsys, home, "kb", "search", "refund paid back")[1]
    assert "UNASSIGNED" in run(capsys, home, "kb", "list")[1]


def test_a_coding_agent_can_use_it_over_mcp(home, tmp_path, capsys):
    (tmp_path / "r.md").write_text("# Refunds\n\nA refund is paid back within five days.")
    run(capsys, home, "kb", "add", str(tmp_path / "r.md"), "--project", "shop")
    run(capsys, home, "map", "--project", "shop", "--refresh")

    async def go():
        args = ["-m", "swf_knowledge.cli", "--home", str(home), "mcp", "--project", "shop"]
        async with (
            stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (r, w),
            ClientSession(r, w) as s,
        ):
            await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            ask = lambda n, a: s.call_tool(n, a)  # noqa: E731
            docs = json.loads((await ask("search_documents", {"query": "refund"})).content[0].text)
            whole = json.loads((await ask("system_map", {})).content[0].text)
            return names, docs, whole

    names, docs, whole = asyncio.run(asyncio.wait_for(go(), 60))
    assert names == {"search_documents", "system_map", "who_uses_route", "decisions", "propose_decision"}
    assert docs["passages"][0]["source"] == "r.md"
    assert whole["components"][0]["routes"][0]["op"] == "GET /api/orders"


def test_nothing_of_the_factory_is_loaded():
    code = (
        "import sys, swf_knowledge.cli, swf_knowledge.mcp\n"
        "sys.exit(str([m for m in sys.modules if m.split('.')[0] == 'swfactory']) if 'swfactory' in sys.modules else 0)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
