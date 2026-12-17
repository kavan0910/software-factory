"""Bring your own API key: stored in the keychain, never in the database, events or any reply; and it decides which
harness answers the next agent call."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from swfactory import credentials, db
from swfactory.config import load_factory
from swfactory.console.app import create_app
from swfactory.harness import ByoHarness, make_harness
from swfactory.harness.base import AgentCall, RealCallsDisabled
from swfactory.harness.fake import FakeHarness
from swfactory.schemas import Questions

# built from pieces: a placeholder that is not a real key, and no scanner mistakes it for one
KEY = "sk-ant-" + "api03-" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789zz9Q"
GKEY = "AI" + "zaSy" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"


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
    return m


@pytest.fixture
def con(factory_root):
    f = load_factory(factory_root)
    return db.connect(f.path(f.spec.paths.state_db))


def test_key_goes_to_the_keychain_and_only_its_last_four_to_the_database(con, kr):
    credentials.save(con, "anthropic", f"  {KEY}\n")
    assert kr.store[("factory/byo-anthropic", "api-key")] == KEY
    assert db.get_control(con, "byo_hint_anthropic") == KEY[-4:]
    dump = json.dumps([tuple(r) for r in con.execute("SELECT * FROM control")])
    assert KEY not in dump and KEY[:20] not in dump
    assert credentials.status(con)["providers"][0]["hint"] == KEY[-4:]


@pytest.mark.parametrize(
    "provider, key",
    [
        ("anthropic", "hunter2"),
        ("anthropic", "AI" + "zaSy" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"),
        ("anthropic", "sk-ant- has spaces inside it"),
        ("gemini", KEY),
        ("nope", KEY),
    ],
)
def test_a_wrong_or_mangled_key_is_refused_without_echoing_it(con, kr, provider, key):
    with pytest.raises(credentials.KeyProblem) as e:
        credentials.save(con, provider, key)
    assert key not in str(e.value) and not kr.store


def test_cannot_switch_on_without_a_key_and_forgetting_switches_off(con, kr):
    with pytest.raises(credentials.KeyProblem):
        credentials.set_enabled(con, True, "anthropic")
    credentials.save(con, "anthropic", KEY)
    credentials.set_enabled(con, True, "anthropic")
    assert credentials.provider_enabled(con) == "anthropic"
    credentials.forget(con, "anthropic")
    assert credentials.provider_enabled(con) is None and not kr.store
    assert credentials.status(con)["providers"][0]["hint"] is None


def test_switch_decides_the_harness_at_each_call(factory_root, con, kr, monkeypatch):
    f = load_factory(factory_root)
    h = make_harness(f)
    assert isinstance(h, ByoHarness) and h.name == "fake"
    call = AgentCall("FACT-1", "pm", "clarify", 1, {}, Questions)
    seen = {}

    def fake_sdk_run(self, call, agent, model, system_prompt):
        seen["key"], seen["allow"] = self._key, self.allow
        raise RealCallsDisabled("stop here: no network in tests")

    monkeypatch.setattr("swfactory.harness.real.SdkHarness.run", fake_sdk_run)
    monkeypatch.setattr(FakeHarness, "run", lambda self, *a: (_ for _ in ()).throw(AssertionError("fake used")))

    credentials.save(con, "anthropic", KEY)
    credentials.set_enabled(con, True, "anthropic")
    with pytest.raises(RealCallsDisabled, match="no network"):
        h.run(call, f.agents["pm"], f.model_for("pm"), "sys")
    # the person's key is used, and it overrides the factory.yaml guard (allow_real_calls is false in the repo)
    assert seen == {"key": KEY, "allow": True} and f.spec.harness.allow_real_calls is False and h.name == "sdk"


def test_switched_off_the_scripted_model_answers(factory_root, con, kr, monkeypatch):
    f = load_factory(factory_root)
    h = make_harness(f)
    called = []
    monkeypatch.setattr(FakeHarness, "run", lambda self, *a: called.append(1) or "scripted")
    credentials.save(con, "anthropic", KEY)  # a stored key does nothing until the switch is on
    assert h.run(AgentCall("F-1", "pm", "clarify", 1, {}, Questions), None, None, "") == "scripted" and called


def test_switch_on_but_key_gone_says_so(factory_root, con, kr):
    f = load_factory(factory_root)
    credentials.save(con, "gemini", GKEY)
    credentials.set_enabled(con, True, "gemini")
    kr.store.clear()  # deleted behind the console's back
    with pytest.raises(RealCallsDisabled, match="none is stored"):
        make_harness(f).run(AgentCall("F-1", "pm", "clarify", 1, {}, Questions), f.agents["pm"], f.model_for("pm"), "")


def test_console_api_never_returns_the_key(factory_root, kr):
    api = TestClient(create_app(factory_root))
    api.get("/api/state")  # picks up the session cookie
    h = {"X-Factory": "1"}
    r = api.post("/api/byo", json={"enabled": True, "provider": "anthropic", "key": KEY}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] and body["providers"][0]["hint"] == KEY[-4:]
    assert KEY not in r.text and KEY not in api.get("/api/byo").text
    st = api.get("/api/state").json()
    assert st["byo"] == "anthropic" and st["harness"] == "sdk"
    bad = api.post("/api/byo", json={"enabled": True, "provider": "anthropic", "key": "nope"}, headers=h)
    assert bad.status_code == 400 and "look like an API key" in bad.text
    assert api.post("/api/byo", json={"enabled": False}, headers=h).json()["enabled"] is False
    assert api.get("/api/state").json()["harness"] == "fake"
    assert api.delete("/api/byo/anthropic", headers=h).json()["providers"][0]["hint"] is None
    # nothing about the key reaches the event log either
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    rows = json.dumps(
        [tuple(r) for r in con.execute("SELECT * FROM events")]
        + [tuple(r) for r in con.execute("SELECT * FROM control")]
    )
    assert KEY not in rows and "byo_key" in rows


def test_writes_to_the_key_endpoint_need_the_console_session(factory_root, kr):
    api = TestClient(create_app(factory_root))
    r = api.post("/api/byo", json={"enabled": True, "provider": "anthropic", "key": KEY})  # no X-Factory, no cookie
    assert r.status_code == 403 and not kr.store
