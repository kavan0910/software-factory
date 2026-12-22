"""Security Lab in the console: one finding's proof, the attack map, and questions answered from what is known."""

import json

import pytest
from fastapi.testclient import TestClient
from test_phase7 import campaign
from test_security_loop import no_rate_limit, urls  # noqa: F401 - fixtures

from swfactory import db, security_view
from swfactory.config import load_factory
from swfactory.console import policy
from swfactory.console.app import create_app
from swfactory.harness import HarnessContext
from swfactory.harness.fake import FakeHarness
from swfactory.redteam import campaign as rt

H = {"X-Factory": "1"}


@pytest.fixture
def api(factory_root):
    c = TestClient(create_app(factory_root))
    c.get("/api/state")
    f = load_factory(factory_root)
    c.con = db.connect(f.path(f.spec.paths.state_db))
    return c


def test_every_security_route_is_for_administrators():
    routes = {k: v for k, v in policy.ROUTES.items() if k[1].startswith("/api/security")}
    assert len(routes) == 6 and set(routes.values()) == {"admin"}


def test_a_proof_shows_both_sides_hides_credentials_and_records_who_looked(line, urls):  # noqa: F811
    [f] = campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)["findings"]
    got = security_view.proof(line.f, line.con, f["id"], "ann@example.com", line.clock())
    assert [r["op"] for r in got["runs"]] == f["ops"] and got["missing"] == []
    for r in got["runs"]:
        assert r["outcome"] == "reproduced" and r["attack"] and r["control"]
        signup = r["attack"][0]
        assert signup["body"]["password"] == "…" and json.loads(signup["answer"])["access_token"] == "…"
    assert "rt-pass-" not in json.dumps(got) and "tok-" not in json.dumps(got)
    [seen] = line.con.execute("SELECT detail FROM events WHERE kind = 'security_proof_viewed'").fetchall()
    assert json.loads(seen[0])["by"] == "ann@example.com"


def test_a_token_in_an_answer_that_was_cut_short_is_hidden_too():
    assert "abc" not in security_view._masked('{"access_token": "abc123", "x": "long tex')
    assert "abc" not in security_view._masked('{"x": 1, "refresh_token": "abc12')


def test_a_proof_is_read_only_from_the_run_folder(line, urls, tmp_path):  # noqa: F811
    [f] = campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)["findings"]
    (tmp_path / "elsewhere").mkdir()
    line.con.execute("UPDATE redteam_findings SET chain_dir = ?", (str(tmp_path / "elsewhere"),))
    got = security_view.proof(line.f, line.con, f["id"], "me", line.clock())
    assert got["runs"] == [] and got["missing"] == f["ops"]  # says what it no longer has


def test_the_view_has_the_map_and_still_no_proof(line, urls):  # noqa: F811
    campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)
    v = security_view.view(line.f, line.con, line.clock())
    assert v["coverage"]["answered"] >= 3 and v["coverage"]["status"] == "done"
    assert "body_contains" not in json.dumps(v) and "rt-pass-" not in json.dumps(v)


def test_the_assistant_gets_findings_but_never_a_proof_and_starts_nothing(line, urls):  # noqa: F811
    campaign(line, rt.LocalStaging(urls["open"]), plants=(), file=False)
    model = FakeHarness({("security-assistant", "security-chat"): [{"answer": "Fix #1 first.", "suggest_scan": True}]})
    ctx = HarnessContext(line.f, line.con, model, line.clock)
    out = security_view.ask(ctx, "What first?", [{"who": "you", "text": "hello"}] * 9)
    assert out["answer"] == "Fix #1 first." and out["suggest_scan"]
    sent = model.calls[0].inputs
    assert sent["known"]["proven_flaws"] and len(sent["earlier"]) == 6
    assert not any(w in json.dumps(sent) for w in ("body_contains", "rt-pass-", "proofs_json", "chain_dir"))
    assert db.get_control(line.con, security_view.WANTED, "") == ""  # suggesting a scan does not start one


def test_ask_and_proof_over_http(api):
    assert api.post("/api/security/ask", json={"question": "?"}, headers=H).status_code == 400
    r = api.post("/api/security/ask", json={"question": "What has not been tested?"}, headers=H).json()
    assert r["scripted"] and "0 open findings" in r["answer"] and "never scanned" in r["answer"]
    assert api.get("/api/security/proof/99").status_code == 404
