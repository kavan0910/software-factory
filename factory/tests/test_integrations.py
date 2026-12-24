"""Admin-configured integrations: secrets stay in the keychain, never in a reply, the database or an event."""

from __future__ import annotations

import httpx
import pytest
from conftest import KNOWS
from fastapi import FastAPI
from fastapi.testclient import TestClient

from swfactory import credentials, db, integrations
from swfactory.config import load_factory
from swfactory.console.integrations_routes import register
from swfactory.sentry import SentryApi, make_sentry
from swfactory.tracker import make_tracker
from swfactory.tracker.jira import JiraTracker

JTOKEN = "ATATT3xFfGF0-SECRETJIRATOKEN-9876"
STOKEN = "sntrys_SECRETSENTRYTOKEN_abcd1234"
GTOKEN = "github_pat_SECRETGITHUBTOKEN_wxyz"


class MemoryKeyring:
    def __init__(self):
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service, user, pw):
        self.store[(service, user)] = pw

    def get_password(self, service, user):
        return self.store.get((service, user))

    def delete_password(self, service, user):
        self.store.pop((service, user), None)


@pytest.fixture
def kr(monkeypatch):
    m = MemoryKeyring()
    monkeypatch.setattr(credentials, "_keyring", lambda: m)
    import keyring

    monkeypatch.setattr(keyring, "get_password", m.get_password)
    return m


@pytest.fixture
def env(factory_root, kr):
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    app = FastAPI()
    register(app, con=con, f=f)
    return f, con, TestClient(app), kr


JIRA = {"site": "https://acme.atlassian.net", "email": "dev@acme.com", "projects": "PIL,OPS"}


def _dump(con) -> str:
    rows = [tuple(r) for r in con.execute("SELECT key, value FROM control")]
    rows += [tuple(r) for r in con.execute("SELECT kind, detail FROM events")]
    return repr(rows)


def test_save_keeps_secrets_out_of_replies_db_and_events(env):
    f, con, c, kr = env
    r = c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": JTOKEN}, "enabled": True})
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["enabled"] and item["configured"]
    tok = next(x for x in item["fields"] if x["key"] == "token")
    assert tok["secret_hint"] == JTOKEN[-4:] and tok["value"] is None
    assert kr.store[("factory/jira", "dev@acme.com")] == JTOKEN
    blobs = [r.text, c.get("/api/integrations").text, _dump(con)]
    c.post("/api/integrations/jira/test")
    blobs.append(_dump(con))
    assert all(JTOKEN not in b for b in blobs)
    ev = con.execute("SELECT detail FROM events WHERE kind='integration_saved'").fetchone()["detail"]
    assert "jira" in ev and "dev@acme.com" not in ev


def test_empty_secret_keeps_stored_and_forget_removes(env):
    f, con, c, kr = env
    c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": JTOKEN}, "enabled": False})
    r = c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": ""}, "enabled": True})
    assert r.status_code == 200 and kr.store[("factory/jira", "dev@acme.com")] == JTOKEN
    r = c.delete("/api/integrations/jira/secrets/token")
    assert r.status_code == 200
    item = r.json()
    assert not kr.store and not item["enabled"] and not item["configured"]
    assert next(x for x in item["fields"] if x["key"] == "token")["secret_hint"] is None


def test_changing_email_moves_the_token(env):
    f, con, c, kr = env
    c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": JTOKEN}, "enabled": False})
    c.put("/api/integrations/jira", json={"values": {**JIRA, "email": "new@acme.com"}, "enabled": False})
    assert kr.store == {("factory/jira", "new@acme.com"): JTOKEN}


@pytest.mark.parametrize(
    "site",
    [
        "ftp://acme.atlassian.net",
        "https://user:pw@acme.atlassian.net",
        "http://169.254.169.254",
        "https://169.254.169.254/latest",
        "http://[fe80::1]",
        "https://metadata.google.internal",
        "file:///etc/passwd",
        "https://bad host",
        "https://acme.atlassian.net/path",
    ],
)
def test_bad_urls_rejected(env, site):
    f, con, c, kr = env
    r = c.put("/api/integrations/jira", json={"values": {**JIRA, "site": site}, "secrets": {"token": JTOKEN}})
    assert r.status_code == 400 and "detail" in r.json()
    assert JTOKEN not in r.text and not kr.store


def test_other_validation(env):
    f, con, c, kr = env
    put = lambda i, **b: c.put(f"/api/integrations/{i}", json=b)  # noqa: E731
    assert put("nope", values={}).status_code == 404
    assert put("jira", values={**JIRA, "bogus": "x"}).status_code == 400
    assert put("jira", values={**JIRA, "email": "not-an-email"}).status_code == 400
    assert put("jira", values=JIRA, secrets={"token": "has space in it"}).status_code == 400
    assert put("jira", values=JIRA, enabled=True).status_code == 400  # no token yet
    assert put("github", values={"kind": "svn"}).status_code == 400
    assert c.delete("/api/integrations/jira/secrets/site").status_code == 400


def test_overrides_switch_the_tracker_and_sentry(env, monkeypatch):
    f, con, c, kr = env
    assert make_tracker(f).__class__.__name__ == "LocalTracker"
    assert make_sentry(f, con, lambda: 0).kind == "local"
    c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": JTOKEN}, "enabled": True})
    c.put(
        "/api/integrations/sentry",
        json={
            "values": {"url": "https://sentry.io", "org": "acme", "project": "web"},
            "secrets": {"token": STOKEN},
            "enabled": True,
        },
    )
    t = make_tracker(f)
    assert isinstance(t, JiraTracker) and f.spec.tracker.projects == ["PIL", "OPS"]
    s = make_sentry(f, con, lambda: 0)
    assert isinstance(s, SentryApi) and s.org == "acme"


def test_disabled_changes_nothing(env):
    f, con, c, kr = env
    before = f.spec.model_dump()
    c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": JTOKEN}, "enabled": False})
    integrations.apply_overrides(f)
    assert f.spec.model_dump() == before


def test_test_endpoint_uses_the_stub_transport_and_hides_the_token(env, monkeypatch):
    f, con, c, kr = env
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.host, req.url.path, req.headers.get("authorization", "")))
        if req.url.path == "/rest/api/3/myself":
            return httpx.Response(200, json={"displayName": "Dev Eloper"})
        if req.url.path.startswith("/api/0/projects/"):
            return httpx.Response(401, json={"detail": f"bad {STOKEN}"})
        raise httpx.ConnectError(f"boom {GTOKEN}")

    monkeypatch.setattr(integrations, "_TRANSPORT", httpx.MockTransport(handler))
    c.put("/api/integrations/jira", json={"values": JIRA, "secrets": {"token": JTOKEN}})
    r = c.post("/api/integrations/jira/test").json()
    assert r["ok"] and "Dev Eloper" in r["detail"] and seen[0][:2] == ("acme.atlassian.net", "/rest/api/3/myself")
    assert c.get("/api/integrations").json()["items"][0]["status"] == "ok"

    c.put(
        "/api/integrations/sentry",
        json={"values": {"url": "https://sentry.io", "org": "acme", "project": "web"}, "secrets": {"token": STOKEN}},
    )
    r = c.post("/api/integrations/sentry/test").json()
    assert not r["ok"] and "401" in r["detail"] and STOKEN not in str(r)

    c.put("/api/integrations/github", json={"values": {"kind": "gh"}, "secrets": {"token": GTOKEN}})
    r = c.post("/api/integrations/github/test").json()
    assert not r["ok"] and GTOKEN not in str(r)
    assert all(t not in _dump(con) for t in (JTOKEN, STOKEN, GTOKEN))


def test_test_before_configured(env):
    f, con, c, kr = env
    assert c.post("/api/integrations/jira/test").json()["ok"] is False
    assert c.post("/api/integrations/nope/test").status_code == 404


def test_list_shape(env):
    f, con, c, kr = env
    items = c.get("/api/integrations").json()["items"]
    assert [i["id"] for i in items] == ["jira", "github-issues", "sentry", "github", "slack", *["confluence"] * KNOWS]
    for i in items:
        assert {"id", "name", "kind", "enabled", "configured", "status", "fields", "docs"} <= set(i)
        assert i["status"] == "unset" or i["id"] == "github"
