"""One project's documents never reach another project: its agents, its people, or a search from the command line."""

from __future__ import annotations

import base64
import json
import sqlite3
import types

import pytest
from test_projects import H, _login, world  # noqa: F401 - `world` is a fixture: two projects and their people

from swfactory import auth, cli, db, embedding, projects, rag
from swfactory.config import GuardrailSpec, LessonsSpec, RagSpec, load_factory
from swfactory.lessons import Lessons
from swfactory.lessons import make_embedder as lessons_embedder
from swfactory.service import Operator

ALPHA = b"# Refunds\n\nCustomers of Alpha may ask for a refund within 30 days of the invoice."
BETA = b"# Refunds\n\nCustomers of Beta may ask for a refund within 90 days of the invoice. Codename BLUEFIN."
QUERY = "how many days do customers have to ask for a refund of an invoice"


@pytest.fixture
def store():
    con = db.connect(":memory:")
    auth.ensure(con)
    for p in ("alpha", "beta"):
        con.execute("INSERT INTO projects (id, name, tracker_keys, created_at) VALUES (?, ?, ?, 1)", (p, p, p.upper()))
    return rag.Store(con, rag.make_embedder("hash", 512), RagSpec(), GuardrailSpec())


def found(store, project) -> str:
    return json.dumps([h.as_input() for h in store.search(QUERY, project=project, k=20, min_score=0)])


# ------------------------------------------------------------------------------- the store


def test_a_search_sees_its_own_project_and_what_an_admin_shared(store):
    a = store.add("alpha.md", ALPHA, project="alpha")
    store.add("beta.md", BETA, project="beta")
    assert "30 days" in found(store, "alpha") and "BLUEFIN" not in found(store, "alpha")
    assert "BLUEFIN" in found(store, "beta") and "30 days" not in found(store, "beta")
    assert found(store, None) == "[]"  # a ticket in no project
    store.assign(a["id"], shared=True)
    assert "30 days" in found(store, "beta") and "30 days" in found(store, None)
    assert "BLUEFIN" not in found(store, None)
    store.assign(a["id"], shared=False)
    assert "30 days" not in found(store, "beta") and "30 days" in found(store, "alpha")


def test_a_caller_that_forgets_the_project_gets_an_error_not_everything(store):
    store.add("alpha.md", ALPHA, project="alpha")
    with pytest.raises(TypeError):
        store.search(QUERY)
    with pytest.raises(TypeError):
        store.docs()
    for nothing in ("", 0, rag.EVERYTHING):
        with pytest.raises(ValueError):
            store.search(QUERY, project=nothing)
    with pytest.raises(ValueError):
        store.add("x.md", b"text here", project=None)
    with pytest.raises(rag.KnowledgeError, match="no project"):
        store.add("x.md", b"text here", project="gamma")


def test_the_same_text_may_live_in_two_projects_but_once_in_each(store):
    one = store.add("a.md", ALPHA, project="alpha")
    two = store.add("b.md", ALPHA, project="beta")
    assert not two["duplicate"] and one["id"] != two["id"]
    assert store.add("again.md", ALPHA, project="beta")["id"] == two["id"]


def test_an_old_document_only_switches_itself_off(store):
    store.add("alpha.md", ALPHA, project="alpha")
    store.add("beta.md", BETA, project="beta")
    now = rag.Store(store.con, rag.HashEmbedder(128), RagSpec(dim=128))
    now.reindex("beta")
    assert now.stale("alpha") and not now.stale("beta")
    assert "BLUEFIN" in found(now, "beta") and found(now, "alpha") == "[]"
    now.add("new.md", b"# New\n\nA refund of an invoice takes two days.", project="alpha")
    assert "two days" in found(now, "alpha") and "30 days" not in found(now, "alpha")  # the rest still works
    assert now.reindex("alpha") == 2 and not now.stale("alpha") and "30 days" in found(now, "alpha")


def test_deleting_a_project_leaves_its_uploads_to_nobody(store):
    con = store.con
    d = store.add("alpha.md", ALPHA, project="alpha")
    store.put_page("alpha", "confluence", "7", 1, "Page", "https://x", b"<p>wiki words</p>")
    con.execute("INSERT INTO kb_spaces (project, space) VALUES ('alpha', 'ENG')")
    projects.delete_project(con, "alpha")
    assert [x["id"] for x in store.unassigned()] == [d["id"]]  # the wiki page is gone
    assert con.execute("SELECT COUNT(*) FROM kb_spaces").fetchone()[0] == 0
    con.execute("INSERT INTO projects (id, name, created_at) VALUES ('alpha', 'Alpha again', 2)")
    assert found(store, "alpha") == "[]"  # a new project of the same name inherits nothing
    assert store.add("new.md", BETA, project="alpha")["id"] == 3  # the wiki page's number, 2, is not given out again


# ------------------------------------------------------------------------------- migration 10


def _version_9(path, owners: list[str], seeded: bool = True) -> None:
    """A state database as version 9 left it, with two documents (three passages) in it."""
    con = sqlite3.connect(path, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(db.SCHEMA)
    for v in range(2, 10):
        db.MIGRATIONS[v](con)
    con.execute("PRAGMA user_version = 9")
    for p in owners:
        con.execute("INSERT INTO projects (id, name, created_at) VALUES (?, ?, 1)", (p, p))
    if seeded:
        db.set_control(con, "projects:seeded", "1")
    e = rag.HashEmbedder(512)
    for doc, texts in ((3, ["alpha words here", "refund within days"]), (8, ["zebra facts"])):
        con.execute(
            "INSERT INTO kb_docs (id, name, sha256, chars, chunks, embedder, masked_json, uploaded_by, created_at)"
            " VALUES (?, ?, ?, 20, ?, 'hash-512', '{\"email\": 1}', 'cli', 5)",
            (doc, f"d{doc}.md", f"sha{doc}", len(texts)),
        )
        for i, t in enumerate(texts):
            con.execute(
                "INSERT INTO kb_chunks (doc, ord, heading, text, vec) VALUES (?, ?, 'H', ?, ?)",
                (doc, i, t, rag._pack(e.embed([f"H\n{t}"])[0])),
            )
    con.close()


@pytest.mark.parametrize(("owners", "goes_to"), [(["solo"], "solo"), (["one", "two"], None), ([], None)])
def test_migration_10_on_a_database_with_documents(tmp_path, owners, goes_to):
    path = tmp_path / "state.db"
    _version_9(path, owners)
    con = db.connect(path)
    assert con.execute("PRAGMA user_version").fetchone()[0] == max(db.MIGRATIONS) >= 10
    store = rag.Store(con, rag.HashEmbedder(512), RagSpec(), GuardrailSpec())
    docs = store.docs(rag.EVERYTHING)
    assert [(d["id"], d["name"], d["project"], d["shared"], d["masked"]) for d in docs] == [
        (8, "d8.md", goes_to, False, {"email": 1}),
        (3, "d3.md", goes_to, False, {"email": 1}),
    ]
    assert store.count(rag.EVERYTHING) == 3 and not con.execute("PRAGMA foreign_key_check").fetchall()
    for p in owners:  # one owner: search works as before; two: nobody is served until an admin picks
        assert bool(store.search("refund within days", project=p)) == (goes_to is not None)
    assert len(store.unassigned()) == (0 if goes_to else 2)
    db.MIGRATIONS[10](con)  # two processes may start at once, and the second runs it again
    rag.migrate(con)
    assert store.count(rag.EVERYTHING) == 3
    sql = con.execute("SELECT sql FROM sqlite_master WHERE name = 'kb_chunks'").fetchone()[0]
    assert "kb_docs_new" not in sql  # the passages point at the table by its real name
    if len(owners) == 2:
        store.assign(3, project="two")
        assert store.search("refund within days", project="two") and not store.search("refund days", project="one")


def test_documents_from_before_projects_go_where_the_tickets_go(tmp_path, factory_root):
    path = tmp_path / "state.db"
    _version_9(path, [], seeded=False)
    con = db.connect(path)
    projects.seed_default(con, load_factory(factory_root).spec)
    assert {r["project"] for r in con.execute("SELECT project FROM kb_docs")} == {"default"}


# ------------------------------------------------------------------------------- the agents


def test_a_ticket_gets_only_its_own_projects_documents(line):
    """Both projects use the same repo: the ticket's own project decides, not the repo."""
    f, con = line.f, line.con
    ops = Operator(f, con=con, tracker=line.tracker, clock=line.clock)
    key = f.spec.tracker.projects[0]
    repo = next(iter(f.spec.repos))
    projects.update_project(con, "default", tracker_keys=[key])
    projects.create_project(con, "Other", ["OTHER"], repos=[repo], known_repos={repo})
    assert ops.kb_add("alpha.md", ALPHA, project="default")["ok"] and ops.kb_add("beta.md", BETA, project="other")["ok"]
    both = {"title": "Ask for a refund", "desc": "A customer can ask for a refund of an invoice within some days."}
    line.ticket(**both)
    line.tick()
    mine = [c for c in line.harness.calls if "knowledge" in c.inputs]
    assert mine and all("BLUEFIN" not in json.dumps(c.inputs) for c in line.harness.calls)
    assert {k["source"] for c in mine for k in c.inputs["knowledge"]} == {"alpha.md"}

    class T:
        key = "OTHER-1"

    con.execute(
        "INSERT INTO tickets (key, repo, title, creator, state, state_since, created_at, updated_at, project)"
        " VALUES ('OTHER-1', ?, 't', 'x', 'clarify', 1, 1, 1, 'other')",
        (repo,),
    )
    ask = {"ticket": {"title": both["title"], "description": both["desc"]}}
    assert {k["source"] for k in line.orch.with_knowledge(T, "pm", "clarify", ask)["knowledge"]} == {"beta.md"}
    con.execute("UPDATE tickets SET project = NULL WHERE key = 'OTHER-1'")  # a key no project owns
    assert line.orch.with_knowledge(T, "pm", "clarify", ask) == ask


def test_a_search_that_breaks_never_stops_a_ticket(line, monkeypatch):
    def broken(*a, **kw):
        raise embedding.EmbedderUnavailable("the model is not on this computer")

    Operator(line.f, con=line.con, tracker=line.tracker).kb_add("alpha.md", ALPHA)
    monkeypatch.setattr(rag.Store, "search", broken)
    line.ticket()
    line.tick()
    assert line.harness.calls and all("knowledge" not in c.inputs for c in line.harness.calls)
    assert "not on this computer" in line.events("knowledge_error")[0]["detail"]


# ------------------------------------------------------------------------------- the console


def _up(c, project, data, **more):
    body = {"name": "doc.md", "content_b64": base64.b64encode(data).decode(), "project": project, **more}
    return c.post("/api/knowledge", json=body, headers=H)


def test_members_reach_only_their_own_projects_documents(world):  # noqa: F811
    admin, alice, bob, carol = (world[w] for w in ("admin", "alice", "bob", "carol"))
    a, b = _up(carol, "alpha", ALPHA), _up(admin, "beta", BETA)
    assert a.status_code == b.status_code == 200, (a.text, b.text)
    a, b = a.json()["id"], b.json()["id"]
    for who, project, theirs, other in ((alice, "alpha", "30 days", "beta"), (bob, "beta", "BLUEFIN", "alpha")):
        page = who.get("/api/knowledge").json()  # their only project
        assert page["project"] == project and [p["id"] for p in page["projects"]] == [project]
        assert len(page["docs"]) == 1 and page["unassigned"] == []
        hits = who.post("/api/knowledge/search", json={"query": QUERY}, headers=H).json()["hits"]
        assert hits and all(theirs in h["text"] for h in hits)
        nope, never = (who.get(f"/api/knowledge?project={p}") for p in (other, "zzz"))
        assert nope.status_code == never.status_code == 404 and nope.text == never.text
        r = who.post("/api/knowledge/search", json={"query": QUERY, "project": other}, headers=H)
        assert r.status_code == 404
    # a document in another project does not exist: the same answer as a number nobody has
    gone, real = bob.delete("/api/knowledge/999", headers=H), bob.delete(f"/api/knowledge/{a}", headers=H)
    assert gone.status_code == real.status_code == 404
    assert gone.text.replace("999", "N") == real.text.replace(str(a), "N")
    assert carol.delete(f"/api/knowledge/{b}", headers=H).status_code == 404


def test_what_each_role_may_do_with_documents(world):  # noqa: F811
    admin, alice, bob, carol = (world[w] for w in ("admin", "alice", "bob", "carol"))
    doc = _up(carol, "alpha", ALPHA).json()["id"]
    assert _up(alice, "alpha", BETA).status_code == 403  # an operator reads
    assert alice.delete(f"/api/knowledge/{doc}", headers=H).status_code == 403
    assert alice.post("/api/knowledge/reindex", json={"project": "alpha"}, headers=H).status_code == 403
    assert _up(carol, "beta", BETA).status_code == 404 and _up(bob, "beta", BETA).status_code == 403
    assert _up(carol, "alpha", BETA, shared=True).status_code == 403  # sharing is the admin's
    for c in (alice, bob, carol):
        assert c.patch(f"/api/knowledge/{doc}", json={"shared": True}, headers=H).status_code == 403
    assert carol.post("/api/knowledge/reindex", json={"project": "alpha"}, headers=H).json()["chunks"] == 1

    assert admin.patch(f"/api/knowledge/{doc}", json={"shared": True}, headers=H).json()["shared"]
    seen = bob.get("/api/knowledge").json()["docs"]
    assert [d["id"] for d in seen] == [doc] and seen[0]["project"] is None  # shared, and not whose it is
    assert "alpha" not in json.dumps(seen) and "carol" not in json.dumps(seen)
    assert carol.delete(f"/api/knowledge/{doc}", headers=H).status_code == 403  # everyone's now
    assert admin.delete(f"/api/knowledge/{doc}", headers=H).status_code == 200


def test_an_account_manager_gets_no_documents_from_the_account_role(world):  # noqa: F811
    _up(world["admin"], "alpha", ALPHA)
    world["admin"].patch(f"/api/users/{world['ids']['bob']}", json={"role": "manager"}, headers=H)
    bob = _login(world["root"], "bob@example.com")
    assert bob.get("/api/knowledge?project=alpha").status_code == 404
    assert _up(bob, "beta", BETA).status_code == 403  # a viewer there


def test_only_an_admin_sees_and_assigns_an_unassigned_document(world):  # noqa: F811
    admin, alice, carol, con = world["admin"], world["alice"], world["carol"], world["con"]
    doc = _up(carol, "alpha", ALPHA).json()["id"]
    con.execute("UPDATE kb_docs SET project = NULL")
    assert alice.get("/api/knowledge").json()["docs"] == [] == alice.get("/api/knowledge").json()["unassigned"]
    assert carol.delete(f"/api/knowledge/{doc}", headers=H).status_code == 404
    assert [d["id"] for d in admin.get("/api/knowledge?project=beta").json()["unassigned"]] == [doc]
    assert admin.patch(f"/api/knowledge/{doc}", json={"project": "nope"}, headers=H).status_code == 400
    assert admin.patch("/api/knowledge/999", json={"project": "beta"}, headers=H).status_code == 404
    assert admin.patch(f"/api/knowledge/{doc}", json={"project": "beta"}, headers=H).status_code == 200
    assert [d["id"] for d in world["bob"].get("/api/knowledge").json()["docs"]] == [doc]


# ------------------------------------------------------------------------------- the command line


def test_the_command_line_names_a_project_once_there_are_two(factory_root, tmp_path, capsys):
    def kb(*a) -> tuple[int, str]:
        code = cli.main(["--root", str(factory_root), "kb", *a])
        out = capsys.readouterr()
        return code, out.out + out.err

    (tmp_path / "alpha.md").write_bytes(ALPHA)
    (tmp_path / "beta.md").write_bytes(BETA)
    assert kb("add", str(tmp_path / "alpha.md"))[0] == 0  # one project: no need to say which
    assert "30 days" in kb("search", QUERY)[1]
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    projects.create_project(con, "Beta", ["BBB"], known_repos=set())
    code, out = kb("search", QUERY)
    assert code == 2 and "say which project" in out and "30 days" not in out
    assert kb("add", str(tmp_path / "beta.md"))[0] == 1
    assert kb("add", str(tmp_path / "beta.md"), "--project", "beta")[0] == 0
    a, b = kb("search", QUERY, "--project", "default")[1], kb("search", QUERY, "--project", "beta")[1]
    assert "30 days" in a and "BLUEFIN" not in a and "BLUEFIN" in b and "30 days" not in b
    assert kb("search", QUERY, "--project", "nope")[0] == 2
    con.execute("UPDATE kb_docs SET project = NULL WHERE name = 'alpha.md'")
    assert "UNASSIGNED" in kb("list")[1] and "alpha.md" not in kb("list", "--project", "beta")[1]
    assert kb("assign", "1", "--project", "beta")[0] == 0 and "30 days" in kb("search", QUERY, "--project", "beta")[1]
    assert kb("assign", "1", "--share")[0] == 0 and "30 days" in kb("search", QUERY, "--project", "default")[1]
    assert "restart it" in kb("reindex")[1] and kb("rm", "1")[0] == 0 and kb("rm", "1")[0] == 1


# ------------------------------------------------------------------------------- search by meaning (the model faked)


class FakeModel:
    made: list[dict] = []

    def __init__(self, name, **kw):
        FakeModel.made.append(kw)
        if kw["local_files_only"] and not FakeModel.here:
            raise ValueError("no files")
        FakeModel.here = True

    here = False

    def embed(self, texts, batch_size):
        import array

        for t in texts:
            v = array.array("f", [0.0] * embedding.DIM)
            v["refund" not in t.lower()] = 1.0
            yield v


@pytest.fixture
def model(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=FakeModel))
    monkeypatch.setattr(embedding, "_model", None)
    FakeModel.made, FakeModel.here = [], False
    return FakeModel


def test_only_indexing_may_download_the_model_and_it_loads_once(model, store):
    s = rag.Store(store.con, rag.make_embedder("fastembed"), RagSpec(embedder="fastembed"))
    with pytest.raises(embedding.EmbedderUnavailable, match="kb reindex"):
        s.embedder.embed_query("refund")  # not here yet: a question does not fetch it
    assert [kw["local_files_only"] for kw in model.made] == [True]
    s.add("a.md", ALPHA, project="alpha")
    assert [kw["local_files_only"] for kw in model.made] == [True, True, False]
    assert s.search("refund", project="alpha")[0].score == 1 and s.search("zebra", project="alpha") == []
    assert lessons_embedder(type("S", (), {"embedder": "fastembed"})).embed("refund")[0] == 1  # the same copy
    assert len(model.made) == 3
    assert all(kw["providers"] == ["CPUExecutionProvider"] and "tmp" not in kw["cache_dir"] for kw in model.made)


def test_lessons_load_the_model_when_the_factory_starts_not_inside_a_ticket(model, monkeypatch):
    import sys

    con, spec = db.connect(":memory:"), LessonsSpec(embedder="fastembed")
    monkeypatch.setitem(sys.modules, "fastembed", None)
    with pytest.raises(embedding.EmbedderUnavailable, match="uv sync --extra semantic"):
        Lessons(con, spec)
    monkeypatch.undo()
    monkeypatch.setitem(sys.modules, "fastembed", types.SimpleNamespace(TextEmbedding=FakeModel))
    monkeypatch.setattr(embedding, "_model", None)
    lessons = Lessons(con, spec)  # the one moment a download may happen
    assert [kw["local_files_only"] for kw in model.made] == [True, False]
    lessons.add("refund first", "clarify", 1.0)
    assert lessons.answer_for("refund", "x", "r") is None and len(model.made) == 2


def test_changing_the_embedder_marks_documents_until_a_reindex(model, store):
    store.add("a.md", ALPHA, project="alpha")
    s = rag.Store(store.con, rag.make_embedder("fastembed"), RagSpec(embedder="fastembed"))
    assert s.stale("alpha") and not s.stale("beta") and s.search("refund", project="alpha") == [] == model.made
    s.reindex("alpha")
    assert not s.stale("alpha") and s.search("refund", project="alpha")


def test_without_the_package_the_message_says_what_to_install(monkeypatch, store, factory_root, capsys, tmp_path):
    import sys

    monkeypatch.setitem(sys.modules, "fastembed", None)
    monkeypatch.setattr(embedding, "_model", None)
    s = rag.Store(store.con, rag.make_embedder("fastembed"), RagSpec(embedder="fastembed"))
    assert s.docs("alpha") == [] and not s.stale("alpha")  # listing needs no model
    with pytest.raises(embedding.EmbedderUnavailable, match="uv sync --extra semantic"):
        s.add("a.md", ALPHA, project="alpha")
    y = factory_root / "factory.yaml"
    y.write_text(y.read_text() + "\nrag: {embedder: fastembed}\n")
    (tmp_path / "alpha.md").write_bytes(ALPHA)
    assert cli.main(["--root", str(factory_root), "kb", "add", str(tmp_path / "alpha.md")]) == 1
    assert "uv sync --extra semantic" in capsys.readouterr().out


def test_each_embedder_has_its_own_floor_and_a_set_one_wins():
    assert rag.HashEmbedder.floor == 0.12 and rag.MeaningEmbedder.floor > 0.4
    assert RagSpec().min_score is None and RagSpec(min_score=0.3).min_score == 0.3


def test_the_real_model_finds_meaning_where_the_hash_embedder_finds_nothing(store):
    """Runs only where the model is installed and already downloaded (`uv sync --extra semantic`); it never fetches."""
    pytest.importorskip("fastembed")
    try:
        embedding.embed(["x"], download=False)
    except embedding.EmbedderUnavailable:
        pytest.skip("the model is not on this computer")
    text = b"# Sessions\n\nPeople are signed out after 15 minutes without activity."
    question = "Log users off when idle"
    store.add("security.md", text, project="alpha")
    assert store.search(question, project="alpha") == []
    s = rag.Store(store.con, rag.make_embedder("fastembed"), RagSpec(embedder="fastembed"))
    s.reindex("alpha")
    s.add("leave.md", b"# Leave\n\nEveryone has 25 days of holiday a year.", project="alpha")
    assert s.search(question, project="alpha")[0].source == "security.md"
