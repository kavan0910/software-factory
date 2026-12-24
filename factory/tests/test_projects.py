"""Projects: who may see and change what, which repos a project uses, and how a ticket lands in a project."""

from __future__ import annotations

import pytest
from conftest import KNOWS
from fastapi.testclient import TestClient

from swfactory import auth, db, projects
from swfactory.config import load_factory
from swfactory.console import policy
from swfactory.console.app import create_app

PW = "correct horse battery"
H = {"X-Factory": "1"}


def _client(root):
    c = TestClient(create_app(root))
    c.get("/api/auth/me")  # takes the CSRF cookie
    return c


def _login(root, email):
    c = _client(root)
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def world(factory_root):
    """An admin, three more accounts, two projects (AAA with alice and carol, BBB with bob) and a ticket in each."""
    admin = _client(factory_root)
    admin.post("/api/auth/setup", json={"email": "root@example.com", "name": "Root", "password": PW}, headers=H)
    ids = {}
    for email, name, role in (
        ("alice@example.com", "Alice", "viewer"),
        ("bob@example.com", "Bob", "viewer"),
        ("carol@example.com", "Carol", "viewer"),
    ):
        r = admin.post("/api/users", json={"email": email, "name": name, "password": PW, "role": role}, headers=H)
        assert r.status_code == 200, r.text
        ids[name.lower()] = r.json()["user"]["id"]
    repo = "pilot-tasktracker"
    for name, key in (("Alpha", "AAA"), ("Beta", "BBB")):
        r = admin.post("/api/projects", json={"name": name, "tracker_keys": key, "repos": [repo]}, headers=H)
        assert r.status_code == 200, r.text
    for pid, email, role in (
        ("alpha", "alice@example.com", "operator"),
        ("alpha", "carol@example.com", "manager"),
        ("beta", "bob@example.com", "viewer"),
    ):
        r = admin.post(f"/api/projects/{pid}/members", json={"email": email, "role": role}, headers=H)
        assert r.status_code == 200, r.text
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    start = f.blueprint.start
    for key, pid, title in (("AAA-1", "alpha", "alpha work"), ("BBB-1", "beta", "beta secret")):
        con.execute(
            "INSERT INTO tickets (key, repo, title, creator, state, state_since, created_at, updated_at, project)"
            " VALUES (?, ?, ?, 'x', ?, 1, 1, 1, ?)",
            (key, repo, title, start, pid),
        )
        con.execute("INSERT INTO ticket_repos (ticket, repo) VALUES (?, ?)", (key, repo))
    return {
        "root": factory_root,
        "admin": admin,
        "alice": _login(factory_root, "alice@example.com"),
        "bob": _login(factory_root, "bob@example.com"),
        "carol": _login(factory_root, "carol@example.com"),
        "ids": ids,
        "con": con,
    }


# ------------------------------------------------------------------------------- the rules are complete


def test_every_api_route_has_an_access_rule(factory_root):
    app = create_app(factory_root)
    missing = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        for method in getattr(route, "methods", None) or ():
            if method in ("HEAD", "OPTIONS"):
                continue
            if policy.rule_for(method, path) is None:
                missing.append(f"{method} {path}")
    assert not missing, f"routes with no access rule (add them to console/policy.py): {missing}"


def test_a_route_nobody_classified_is_refused(world):
    app = world["alice"].app
    app.get("/api/zz-new")(lambda: {"leak": "everything"})  # a future endpoint, added without a rule
    r = world["alice"].get("/api/zz-new")
    assert r.status_code == 403 and "no access rule" in r.json()["detail"]
    assert world["admin"].get("/api/zz-new").status_code == 403  # not even an admin: it must be classified


# ------------------------------------------------------------------------------- one person, one project


def test_a_member_sees_only_their_projects_tickets_everywhere(world):
    alice = world["alice"]
    assert [t["key"] for t in alice.get("/api/tickets").json()] == ["AAA-1"]
    assert [t["key"] for t in world["bob"].get("/api/tickets").json()] == ["BBB-1"]
    assert {t["key"] for t in world["admin"].get("/api/tickets").json()} == {"AAA-1", "BBB-1"}
    assert alice.get("/api/tickets/AAA-1").status_code == 200
    bp = alice.get("/api/blueprint").json()
    assert {t["key"] for ts in bp["tickets"].values() for t in ts} == {"AAA-1"}
    assert all(x["ticket"] != "BBB-1" for x in bp["recent"])
    assert alice.get("/api/metrics").json()["tickets"] == 1
    assert world["admin"].get("/api/metrics").json()["tickets"] == 2
    assert "BBB-1" not in alice.get("/api/state").text and "beta secret" not in alice.get("/api/tickets").text


def test_another_projects_ticket_does_not_exist_for_you(world):
    alice = world["alice"]
    nope = alice.get("/api/tickets/ZZZ-9")  # never existed
    other = alice.get("/api/tickets/BBB-1")  # exists, in a project alice is not in
    assert other.status_code == nope.status_code == 404
    assert other.json()["detail"].replace("BBB-1", "X") == nope.json()["detail"].replace("ZZZ-9", "X")  # same answer
    for method, path in (
        ("get", "/api/tickets/BBB-1/artifact?path=spec.json"),
        ("get", "/api/tickets/BBB-1/runs/dev/1"),
        ("get", "/api/tickets/BBB-1/versions"),
        ("get", "/api/hooks?ticket=BBB-1"),
        ("post", "/api/tickets/BBB-1/steer"),
        ("post", "/api/tickets/BBB-1/answer"),
        ("post", "/api/tickets/BBB-1/pause"),
        ("post", "/api/tickets/BBB-1/resume"),
        ("post", "/api/tickets/BBB-1/tpm-note"),
        ("post", "/api/tickets/BBB-1/hooks/retry"),
        ("post", "/api/tickets/BBB-1/artifacts/spec/1/comments"),
    ):
        r = getattr(alice, method)(path, headers=H, **({"json": {"note": "x"}} if method == "post" else {}))
        assert r.status_code == 404, (path, r.status_code, r.text)


def test_the_role_in_a_project_decides_what_you_may_change(world):
    bob, alice = world["bob"], world["alice"]  # bob: viewer in beta; alice: operator in alpha
    assert bob.get("/api/tickets/BBB-1").status_code == 200  # a viewer reads
    r = bob.post("/api/tickets/BBB-1/steer", json={"note": "do it"}, headers=H)
    assert r.status_code == 403 and "role" in r.json()["detail"]  # but changes nothing
    assert alice.post("/api/tickets/AAA-1/steer", json={"note": "do it"}, headers=H).status_code != 403
    assert alice.post("/api/tickets/AAA-1/pause", headers=H).status_code == 200


def test_starting_a_ticket_needs_operator_in_that_project(world):
    alice, bob = world["alice"], world["bob"]
    assert bob.post("/api/tickets", json={"project": "beta", "title": "t"}, headers=H).status_code == 403  # viewer
    assert alice.post("/api/tickets", json={"project": "beta", "title": "t"}, headers=H).status_code == 404  # not hers
    assert alice.post("/api/tickets", json={"title": "t"}, headers=H).status_code == 200  # her only project: implied
    r = alice.post("/api/tickets", json={"project": "alpha", "title": "Add export"}, headers=H)
    assert r.status_code == 200 and r.json()["key"].startswith("AAA-")  # filed under the project's tracker key
    assert bob.post("/api/tickets", json={"key": "AAA-1"}, headers=H).status_code == 404  # existing: by its key


def test_the_projects_a_person_is_in_are_the_only_ones_listed(world):
    assert [p["id"] for p in world["alice"].get("/api/projects").json()] == ["alpha"]
    assert world["alice"].get("/api/projects/beta").status_code == 404
    assert world["alice"].get("/api/projects/nope").status_code == 404  # the same answer as a real one she is not in
    assert {p["id"] for p in world["admin"].get("/api/projects").json()} >= {"alpha", "beta"}
    me = world["alice"].get("/api/auth/me").json()
    assert me["projects"] == [{"id": "alpha", "name": "Alpha", "role": "operator"}] and me["can"]["write"]
    assert not world["bob"].get("/api/auth/me").json()["can"]["write"]  # viewer everywhere: nothing to offer


def test_colleagues_emails_are_for_managers_only(world):
    seen_by_operator = world["alice"].get("/api/projects/alpha").json()["members"]
    assert {m["name"] for m in seen_by_operator} == {"Alice", "Carol"} and all(
        "email" not in m for m in seen_by_operator
    )
    seen_by_manager = world["carol"].get("/api/projects/alpha").json()["members"]
    assert {m["email"] for m in seen_by_manager} == {"alice@example.com", "carol@example.com"}


def test_factory_wide_controls_are_not_a_projects_to_give(world):
    for who in ("alice", "carol", "bob"):  # a project manager included
        c = world[who]
        for method, path in (
            ("get", "/api/benchmarks"),
            ("get", "/api/definition"),
            ("get", "/api/releases"),
            ("get", "/api/charters"),
            *[("patch", "/api/knowledge/1")] * KNOWS,
            ("get", "/api/log"),
            ("get", "/api/repos"),
            ("get", "/api/hooks"),
            ("get", "/api/byo"),
            ("get", "/api/integrations"),
            ("get", "/api/users"),
            ("post", "/api/line/pause"),
            ("post", "/api/hold/release"),
            ("post", "/api/projects"),
        ):
            assert getattr(c, method)(path, headers=H).status_code == 403, (who, path)
    assert world["alice"].get("/api/scorers").json()["improvements"] == []  # about the whole factory


def test_a_global_manager_keeps_settings_but_still_sees_only_their_projects(world):
    admin = world["admin"]
    admin.patch(f"/api/users/{world['ids']['bob']}", json={"role": "manager"}, headers=H)
    bob = _login(world["root"], "bob@example.com")
    assert bob.get("/api/byo").status_code == 200 and bob.get("/api/integrations").status_code == 200
    assert bob.get("/api/benchmarks").status_code == 403
    assert bob.get("/api/knowledge").status_code == (200 if KNOWS else 403)
    assert bob.get("/api/log").status_code == 403  # the runner's output names every project's tickets
    assert [t["key"] for t in bob.get("/api/tickets").json()] == ["BBB-1"]
    assert bob.get("/api/tickets/AAA-1").status_code == 404


def test_a_ticket_says_what_you_may_do_to_it_in_its_own_project(world):
    alice, bob, admin = world["alice"], world["bob"], world["admin"]
    here = alice.get("/api/tickets/AAA-1").json()
    assert (here["your_role"], here["project"], here["project_name"], here["repos"]) == (
        "operator",
        "alpha",
        "Alpha",
        ["pilot-tasktracker"],
    )
    assert [t["your_role"] for t in alice.get("/api/tickets").json()] == ["operator"]
    assert bob.get("/api/tickets/BBB-1").json()["your_role"] == "viewer"
    assert admin.get("/api/tickets/BBB-1").json()["your_role"] == "manager"
    # the same person, a viewer in one project and an operator in another: each ticket answers for itself
    r = admin.post("/api/projects/beta/members", json={"email": "alice@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 200
    alice = _login(world["root"], "alice@example.com")
    assert {t["key"]: t["your_role"] for t in alice.get("/api/tickets").json()} == {
        "AAA-1": "operator",
        "BBB-1": "viewer",
    }
    assert alice.post("/api/tickets/BBB-1/pause", headers=H).status_code == 403
    assert {p["id"]: p["role"] for p in alice.get("/api/auth/me").json()["projects"]} == {
        "alpha": "operator",
        "beta": "viewer",
    }


def test_an_admin_is_offered_every_project_to_start_a_ticket_in(world):
    mine = world["admin"].get("/api/auth/me").json()
    assert {p["id"] for p in mine["projects"]} >= {"alpha", "beta"}
    assert {p["role"] for p in mine["projects"]} == {"manager"}


# ------------------------------------------------------------------------------- project managers and admins


def test_a_project_manager_cannot_reach_into_another_projects_people(world):
    carol, admin = world["carol"], world["admin"]
    bob = world["ids"]["bob"]
    assert carol.patch(f"/api/projects/beta/members/{bob}", json={"role": "manager"}, headers=H).status_code == 404
    assert carol.delete(f"/api/projects/beta/members/{bob}", headers=H).status_code == 404
    # a member's id under a project they manage does not reach someone who sits only in another one
    assert carol.patch(f"/api/projects/alpha/members/{bob}", json={"role": "manager"}, headers=H).status_code == 404
    assert carol.delete(f"/api/projects/alpha/members/{bob}", headers=H).status_code == 404
    seats = {m["user_id"]: m["role"] for m in admin.get("/api/projects/beta").json()["members"]}
    assert seats == {bob: "viewer"}


def test_a_project_manager_runs_their_people_but_not_the_projects_keys(world):
    carol, admin = world["carol"], world["admin"]
    dave = admin.post(
        "/api/users", json={"email": "dave@example.com", "name": "Dave", "password": PW, "role": "viewer"}, headers=H
    ).json()["user"]["id"]
    r = carol.post("/api/projects/alpha/members", json={"email": "dave@example.com", "role": "operator"}, headers=H)
    assert r.status_code == 200
    assert carol.patch(f"/api/projects/alpha/members/{dave}", json={"role": "viewer"}, headers=H).status_code == 200
    assert carol.delete(f"/api/projects/alpha/members/{dave}", headers=H).status_code == 200
    assert carol.patch("/api/projects/alpha", json={"name": "Alpha team"}, headers=H).status_code == 200
    assert carol.patch("/api/projects/alpha", json={"tracker_keys": "ZZZ"}, headers=H).status_code == 403
    assert carol.put("/api/projects/alpha/repos", json={"repos": []}, headers=H).status_code == 403
    assert carol.delete("/api/projects/alpha", headers=H).status_code == 403
    assert (
        carol.post(
            "/api/projects/beta/members", json={"email": "dave@example.com", "role": "viewer"}, headers=H
        ).status_code
        == 404
    )
    assert (
        world["alice"]
        .post("/api/projects/alpha/members", json={"email": "dave@example.com", "role": "viewer"}, headers=H)
        .status_code
        == 403
    )
    r = carol.post("/api/projects/alpha/members", json={"email": "root@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 400 and "admins" in r.json()["detail"]  # admins need no seat
    r = carol.post("/api/projects/alpha/members", json={"email": "ghost@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 404


def test_removing_an_account_or_a_project_cleans_up(world):
    admin, con = world["admin"], world["con"]
    assert admin.delete(f"/api/users/{world['ids']['alice']}", headers=H).status_code == 200
    assert (
        con.execute("SELECT COUNT(*) FROM project_members WHERE user_id = ?", (world["ids"]["alice"],)).fetchone()[0]
        == 0
    )
    r = admin.delete("/api/projects/alpha", headers=H)
    assert r.status_code == 409 and "ticket" in r.json()["detail"]  # a project with history stays
    con.execute("DELETE FROM tickets WHERE project = 'beta'")
    assert admin.delete("/api/projects/beta", headers=H).status_code == 200


def test_tracker_keys_belong_to_one_project(world):
    admin = world["admin"]
    r = admin.post("/api/projects", json={"name": "Gamma", "tracker_keys": "AAA"}, headers=H)
    assert r.status_code == 409 and "already belongs" in r.json()["detail"]
    for bad in ("a", "1AB", "TOOLONGKEY1", "A-B"):
        assert admin.post("/api/projects", json={"name": "Gamma", "tracker_keys": bad}, headers=H).status_code == 400
    assert admin.post("/api/projects", json={"name": "alpha", "tracker_keys": "GGG"}, headers=H).status_code == 409
    assert (
        admin.post(
            "/api/projects", json={"name": "Gamma", "tracker_keys": "GGG", "repos": ["nope"]}, headers=H
        ).status_code
        == 400
    )
    r = admin.patch("/api/projects/alpha", json={"tracker_keys": "AAB"}, headers=H)
    assert r.status_code == 409 and "still has tickets" in r.json()["detail"]  # AAA-1 would be orphaned


# ------------------------------------------------------------------------------- repos


def test_repos_connect_to_projects_and_show_where_they_are_used(world):
    admin = world["admin"]
    r = admin.post("/api/repos", json={"name": "billing-api", "url": "https://github.com/acme/billing-api"}, headers=H)
    assert r.status_code == 200
    repos = {x["name"]: x for x in admin.get("/api/repos").json()}
    assert repos["billing-api"]["source"] == "console" and repos["billing-api"]["projects"] == []
    assert {p["id"] for p in repos["pilot-tasktracker"]["projects"]} == {"alpha", "beta", "default"}
    r = admin.put("/api/projects/alpha/repos", json={"repos": ["billing-api"]}, headers=H)
    assert r.status_code == 409 and "pilot-tasktracker" in r.json()["detail"]  # AAA-1 is still working on it
    r = admin.put("/api/projects/alpha/repos", json={"repos": ["pilot-tasktracker", "billing-api"]}, headers=H)
    assert r.status_code == 200 and r.json()["repos"] == ["pilot-tasktracker", "billing-api"]
    assert admin.delete("/api/repos/billing-api", headers=H).status_code == 409  # a project uses it
    assert admin.delete("/api/repos/pilot-tasktracker", headers=H).status_code == 409  # from factory.yaml
    admin.put("/api/projects/alpha/repos", json={"repos": ["pilot-tasktracker"]}, headers=H)
    assert admin.delete("/api/repos/billing-api", headers=H).status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/acme/x",  # not https
        "https://user:tok@github.com/acme/x",  # credentials in the address
        "https://github.com/acme",  # not a repo
        "https://localhost/acme/x",
        "https://10.0.0.1/acme/x",
        "https://github.com/acme/x?token=1",
        "git@github.com:acme/x.git",
        "https://github.com/ac me/x",
    ],
)
def test_a_repo_address_must_be_a_plain_https_repo(world, url):
    r = world["admin"].post("/api/repos", json={"name": "x", "url": url}, headers=H)
    assert r.status_code == 400, url


def test_two_repos_cannot_share_a_clone_directory(world):
    admin = world["admin"]
    assert (
        admin.post("/api/repos", json={"name": "a", "url": "https://github.com/acme/api"}, headers=H).status_code == 200
    )
    r = admin.post("/api/repos", json={"name": "b", "url": "https://gitlab.com/other/api.git"}, headers=H)
    assert r.status_code == 409 and "collide" in r.json()["detail"]
    assert (
        admin.post("/api/repos", json={"name": "a", "url": "https://github.com/acme/other"}, headers=H).status_code
        == 409
    )


def test_console_repos_join_the_loaded_config(world, factory_root):
    world["admin"].post(
        "/api/repos", json={"name": "web", "url": "https://github.com/acme/web", "default_branch": "dev"}, headers=H
    )
    f = load_factory(factory_root)
    assert "web" not in f.spec.repos
    projects.apply_repos(f, world["con"])
    assert f.spec.repos["web"].default_branch == "dev" and f.spec.repos["web"].url == "https://github.com/acme/web"


# ------------------------------------------------------------------------------- how a ticket lands in a project


def test_intake_files_a_ticket_in_the_project_that_owns_its_key_on_that_projects_repo(line):
    con = line.con
    projects.add_repo(con, line.f.spec.repos, "payments-api", "https://github.com/acme/payments-api")
    projects.apply_repos(line.f, con)
    p = projects.create_project(con, "Payments", "PAY", repos=["payments-api"], known_repos=set(line.f.spec.repos))
    old = line.ticket()  # FACT-n: the default project
    new = line.tracker.create(
        "PAY", "Add refunds", "Customers need refunds.", "alice", assignee=line.f.spec.tracker.bot
    ).key
    line.tick()
    t_old, t_new = line.orch.ticket(old), line.orch.ticket(new)
    assert (t_old.repo, t_new.repo) == ("pilot-tasktracker", "payments-api")
    rows = {r["key"]: (r["project"], r["repo"]) for r in con.execute("SELECT key, project, repo FROM tickets")}
    assert rows[old][0] == "default" and rows[new] == (p["id"], "payments-api")
    assert projects.ticket_repo_names(con, new) == ["payments-api"]  # many-to-many, one for now
    stray = line.tracker.create("ZZZ", "No owner", "x", "alice", assignee=line.f.spec.tracker.bot).key
    line.tick()
    assert con.execute("SELECT 1 FROM tickets WHERE key = ?", (stray,)).fetchone() is None  # no project owns ZZZ


# ------------------------------------------------------------------------------- the upgrade


def test_the_first_start_after_the_upgrade_keeps_everything_where_it_was(factory_root):
    f = load_factory(factory_root)
    con = db.connect(":memory:")
    auth.ensure(con)
    admin = auth.create_first_admin(con, "root@example.com", "Root", PW)
    op = auth.create_user(con, "op@example.com", "Op", PW, "operator")
    auth.create_user(con, "mg@example.com", "Mg", PW, "manager")
    off = auth.create_user(con, "off@example.com", "Off", PW, "viewer")
    auth.update_user(con, off["id"], disabled=True)
    con.execute(
        "INSERT INTO tickets (key, repo, title, creator, state, state_since, created_at, updated_at)"
        " VALUES ('FACT-1', 'pilot-tasktracker', 't', 'x', ?, 1, 1, 1)",
        (f.blueprint.start,),
    )
    assert projects.seed_default(con, f.spec) is True
    assert projects.seed_default(con, f.spec) is False  # once
    p = projects.get_project(con, "default", members=True)
    assert p["repos"] == list(f.spec.repos) and p["tracker_keys"] == f.spec.tracker.projects and p["tickets"] == 1
    assert {m["name"]: m["role"] for m in p["members"]} == {
        "Op": "operator",
        "Mg": "manager",
    }  # not admins, not disabled
    assert projects.ticket_project(con, "FACT-1") == "default" and projects.ticket_repo_names(con, "FACT-1") == [
        "pilot-tasktracker"
    ]
    assert projects.access_for(con, admin).everything
    a = projects.access_for(con, op)
    assert a.allows("default", "operator") and not a.allows("default", "manager") and not a.allows("other", "viewer")
    con.execute("DELETE FROM tickets")
    projects.delete_project(con, "default")
    projects.seed_default(con, f.spec)
    assert con.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0  # deleting it sticks


def test_a_database_from_before_projects_gains_the_tables_and_the_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(db.SCHEMA)
    c.execute("PRAGMA user_version = 3")
    c.commit()
    c.close()
    con = db.connect(path)
    assert "project" in {r[1] for r in con.execute("PRAGMA table_info(tickets)")}
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"projects", "project_repos", "project_members", "ticket_repos", "extra_repos"} <= tables
    assert con.execute("PRAGMA user_version").fetchone()[0] == max(db.MIGRATIONS)
    db.connect(path)  # and again: nothing to do
