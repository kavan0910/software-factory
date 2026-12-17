"""Accounts, sessions, roles and invites: who can sign in, and what each role may change."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from swfactory import auth, db
from swfactory.config import load_factory
from swfactory.console.app import create_app

PW = "correct horse battery"
H = {"X-Factory": "1"}


@pytest.fixture
def con(factory_root):
    f = load_factory(factory_root)
    c = db.connect(f.path(f.spec.paths.state_db))
    auth.ensure(c)
    return c


# ----------------------------------------------------------------------------------------------- the auth module


def test_passwords_are_scrypt_hashes_and_wrong_ones_fail():
    h = auth.hash_password(PW)
    assert h.startswith("scrypt$") and PW not in h
    assert auth.verify_password(PW, h) and not auth.verify_password(PW + "x", h)
    assert not auth.verify_password(PW, None) and not auth.verify_password(PW, "garbage")
    with pytest.raises(auth.AuthError):
        auth.hash_password("short")


def test_first_admin_only_once_and_sessions_are_stored_hashed(con):
    a = auth.create_first_admin(con, "Boss@Example.com", "Boss", PW)
    assert a["role"] == "admin" and a["email"] == "boss@example.com"
    with pytest.raises(auth.AuthError) as e:
        auth.create_first_admin(con, "evil@example.com", "x", PW)
    assert e.value.status == 409
    token = auth.create_session(con, a["id"])
    assert token not in str(list(map(tuple, con.execute("SELECT * FROM sessions"))))
    assert auth.user_for_token(con, token)["id"] == a["id"]
    auth.destroy_session(con, token)
    assert auth.user_for_token(con, token) is None


def test_session_expires_and_disabled_user_is_signed_out(con):
    a = auth.create_first_admin(con, "a@example.com", "A", PW)
    u = auth.create_user(con, "u@example.com", "U", PW, "operator")
    t = auth.create_session(con, u["id"], now=1000.0)
    assert auth.user_for_token(con, t, now=1000.0 + auth.SESSION_TTL_S - 5)
    assert auth.user_for_token(con, t, now=1000.0 + auth.SESSION_TTL_S * 3) is None
    t2 = auth.create_session(con, u["id"])
    auth.update_user(con, u["id"], disabled=True)
    assert auth.user_for_token(con, t2) is None
    with pytest.raises(auth.AuthError) as e:
        auth.authenticate(con, "u@example.com", PW)
    assert e.value.status == 403
    assert a  # the admin is unaffected


def test_unknown_email_and_wrong_password_look_the_same(con):
    auth.create_first_admin(con, "a@example.com", "A", PW)
    msgs = set()
    for email, pw in (("a@example.com", "wrong-wrong-wrong"), ("nobody@example.com", PW)):
        with pytest.raises(auth.AuthError) as e:
            auth.authenticate(con, email, pw)
        msgs.add((e.value.status, str(e.value)))
    assert len(msgs) == 1


def test_there_is_always_one_active_admin(con):
    a = auth.create_first_admin(con, "a@example.com", "A", PW)
    for change in (dict(role="viewer"), dict(disabled=True)):
        with pytest.raises(auth.AuthError):
            auth.update_user(con, a["id"], **change)
    with pytest.raises(auth.AuthError):
        auth.delete_user(con, a["id"])
    b = auth.create_user(con, "b@example.com", "B", PW, "admin")
    auth.update_user(con, a["id"], role="viewer")  # fine now: b is another active admin
    assert b


def test_password_change_signs_the_user_out_everywhere(con):
    auth.create_first_admin(con, "a@example.com", "A", PW)
    u = auth.create_user(con, "u@example.com", "U", PW, "operator")
    t = auth.create_session(con, u["id"])
    auth.update_user(con, u["id"], password="another long password")
    assert auth.user_for_token(con, t) is None
    assert auth.authenticate(con, "u@example.com", "another long password")["id"] == u["id"]


def test_invite_makes_exactly_one_account_and_expires(con):
    a = auth.create_first_admin(con, "a@example.com", "A", PW)
    inv = auth.create_invite(con, a["id"], "viewer", 10, now=1000.0)
    assert len(inv["code"]) == 9 and "-" in inv["code"]
    assert inv["code"] not in str(list(map(tuple, con.execute("SELECT * FROM invites"))))  # stored hashed
    typed = inv["code"].lower().replace("-", " ")  # forgiving about case and separators
    u = auth.redeem_invite(con, typed, "new@example.com", "New", PW, now=1100.0)
    assert u["role"] == "viewer"
    with pytest.raises(auth.AuthError, match="already used"):
        auth.redeem_invite(con, inv["code"], "second@example.com", "Two", PW, now=1100.0)
    old = auth.create_invite(con, a["id"], "operator", 5, now=1000.0)
    with pytest.raises(auth.AuthError, match="expired"):
        auth.redeem_invite(con, old["code"], "late@example.com", "L", PW, now=1000.0 + 301)
    rev = auth.create_invite(con, a["id"], "operator", 5)
    auth.revoke_invite(con, rev["id"])
    with pytest.raises(auth.AuthError, match="isn't valid"):
        auth.redeem_invite(con, rev["code"], "r@example.com", "R", PW)
    statuses = {i["id"]: i["status"] for i in auth.list_invites(con, now=1100.0)}
    assert statuses[inv["id"]] == "used" and statuses[rev["id"]] == "revoked" and statuses[old["id"]] == "active"


def test_failed_signup_with_taken_email_does_not_burn_the_code(con):
    a = auth.create_first_admin(con, "a@example.com", "A", PW)
    inv = auth.create_invite(con, a["id"], "operator", 10)
    with pytest.raises(auth.AuthError) as e:
        auth.redeem_invite(con, inv["code"], "a@example.com", "dup", PW)
    assert e.value.status == 409
    assert auth.redeem_invite(con, inv["code"], "fresh@example.com", "F", PW)["email"] == "fresh@example.com"


def test_limiter_blocks_then_recovers():
    lim = auth.Limiter(3, 60)
    for _ in range(3):
        lim.fail("k", now=0)
    assert lim.retry_after("k", now=10) == pytest.approx(50)
    assert lim.retry_after("k", now=61) == 0
    assert lim.retry_after("other", now=10) == 0


def test_authorize_matrix():
    admin, op, viewer = ({"role": r} for r in ("admin", "operator", "viewer"))
    assert auth.authorize(None, "GET", "/api/tickets") == (401, "sign in")
    assert auth.authorize(viewer, "GET", "/api/tickets") is None
    assert auth.authorize(viewer, "POST", "/api/tickets")[0] == 403
    assert auth.authorize(op, "POST", "/api/tickets") is None
    for path in ("/api/users", "/api/invites", "/api/byo", "/api/integrations/jira"):
        assert auth.authorize(op, "GET", path)[0] == 403 and auth.authorize(admin, "POST", path) is None


# ------------------------------------------------------------------------------------------------- over HTTP


def _client(root, **kw):
    c = TestClient(create_app(root, **kw))
    c.get("/api/auth/me")  # takes the CSRF cookie
    return c


def test_open_local_mode_until_the_first_account(factory_root):
    c = _client(factory_root)
    me = c.get("/api/auth/me").json()
    assert me["setup_needed"] and not me["auth_required"] and me["can"]["admin"]
    assert c.get("/api/state").status_code == 200  # as before accounts existed
    assert c.get("/api/users").status_code == 409


def test_setup_then_everything_needs_a_session(factory_root):
    c = _client(factory_root)
    r = c.post("/api/auth/setup", json={"email": "a@example.com", "name": "A", "password": PW}, headers=H)
    assert r.status_code == 200 and r.json()["user"]["role"] == "admin" and "factory_session" in c.cookies
    assert c.post("/api/auth/setup", json={"email": "b@example.com", "password": PW}, headers=H).status_code == 409
    anon = _client(factory_root)
    assert anon.get("/api/state").status_code == 401 and anon.get("/api/tickets").status_code == 401
    assert anon.get("/api/auth/me").json()["auth_required"]
    assert c.get("/api/state").status_code == 200


def test_roles_over_http(factory_root):
    admin = _client(factory_root)
    admin.post("/api/auth/setup", json={"email": "a@example.com", "name": "A", "password": PW}, headers=H)
    for email, role in (("op@example.com", "operator"), ("v@example.com", "viewer")):
        r = admin.post("/api/users", json={"email": email, "name": role, "password": PW, "role": role}, headers=H)
        assert r.status_code == 200, r.text
    assert "password" not in admin.get("/api/users").text and "scrypt" not in admin.get("/api/users").text

    def login(email):
        c = _client(factory_root)
        r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
        assert r.status_code == 200, r.text
        return c

    op, viewer = login("op@example.com"), login("v@example.com")
    assert op.get("/api/state").status_code == 200 and viewer.get("/api/state").status_code == 200
    for c in (op, viewer):
        assert c.get("/api/users").status_code == 403 and c.get("/api/byo").status_code == 403
        assert (
            c.post(
                "/api/users", json={"email": "x@example.com", "password": PW, "role": "admin"}, headers=H
            ).status_code
            == 403
        )
    assert viewer.post("/api/line/pause", headers=H).status_code == 403
    assert op.post("/api/line/pause", headers=H).status_code == 200
    assert admin.get("/api/byo").status_code == 200


def test_admin_cannot_lock_themselves_out_and_invites_work_end_to_end(factory_root):
    admin = _client(factory_root)
    me = admin.post("/api/auth/setup", json={"email": "a@example.com", "name": "A", "password": PW}, headers=H).json()[
        "user"
    ]
    assert admin.patch(f"/api/users/{me['id']}", json={"disabled": True}, headers=H).status_code == 409
    assert admin.delete(f"/api/users/{me['id']}", headers=H).status_code == 409
    inv = admin.post("/api/invites", json={"role": "viewer", "minutes": 10}, headers=H).json()
    guest = _client(factory_root)
    r = guest.post(
        "/api/auth/signup", json={"code": inv["code"], "email": "g@example.com", "name": "G", "password": PW}, headers=H
    )
    assert r.status_code == 200 and r.json()["user"]["role"] == "viewer"
    assert inv["code"] not in admin.get("/api/users").text
    assert guest.post("/api/auth/logout", headers=H).status_code == 200
    assert guest.get("/api/state").status_code == 401


def test_login_is_rate_limited(factory_root):
    c = _client(factory_root)
    c.post("/api/auth/setup", json={"email": "a@example.com", "name": "A", "password": PW}, headers=H)
    bad = _client(factory_root)
    codes = [
        bad.post(
            "/api/auth/login", json={"email": "a@example.com", "password": "nope-nope-nope"}, headers=H
        ).status_code
        for _ in range(10)
    ]
    assert codes[:8] == [401] * 8 and codes[8] == 429
    assert bad.post("/api/auth/login", json={"email": "a@example.com", "password": PW}, headers=H).status_code == 429


def test_public_url_is_never_open_and_setup_needs_the_printed_token(factory_root, capsys):
    app = create_app(factory_root, public_url="https://factory.example.com")
    token = app.state.setup_token
    assert token and token in capsys.readouterr().out
    c = TestClient(app, base_url="https://factory.example.com")
    c.get("/api/auth/me")
    assert c.get("/api/state").status_code == 401  # no account yet, still locked
    body = {"email": "a@example.com", "name": "A", "password": PW}
    assert c.post("/api/auth/setup", json={**body, "setup_token": "guess"}, headers=H).status_code == 403
    assert c.post("/api/auth/setup", json=body, headers=H).status_code == 403
    assert c.post("/api/auth/setup", json={**body, "setup_token": token}, headers=H).status_code == 200
    assert c.get("/api/state").status_code == 200


def test_cli_creates_an_admin_with_a_generated_password(factory_root, capsys):
    from swfactory.cli import main

    assert main(["--root", str(factory_root), "admin", "create", "--email", "Me@Example.com"]) == 0
    out = capsys.readouterr().out
    assert "Created admin me@example.com" in out
    pw = out.split("change it under Users > Reset password): ")[1].strip()
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    assert auth.authenticate(con, "me@example.com", pw)["role"] == "admin"
    assert main(["--root", str(factory_root), "admin", "create", "--email", "me@example.com"]) == 1  # already exists
