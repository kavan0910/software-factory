"""Security Lab phase 1: attacks as data. The runner's three outcomes, against real planted and clean targets."""

import json

import httpx
import pytest
from test_phase7 import make_target, serve

from swfactory.redteam import steps
from swfactory.redteam.probes import Guard, ScopeViolation

SCOPE = {
    "allowed_methods": ["GET", "POST", "PATCH", "DELETE"],
    "max_requests": 200,
    "max_rps": 10000,
    "signup": {
        "path": "/api/auth/register",
        "token": "access_token",
        "body": {"email": "{who}-{run}@example.com", "name": "{who}", "password": "pw-{run}"},
    },
    "actions": {"project": {"method": "POST", "path": "/api/projects", "body": {"name": "P"}}},
}
SETUP = [
    {"as": "victim", "use": "project", "save": {"vp": "id"}},
    {
        "as": "victim",
        "method": "POST",
        "path": "/api/projects/{vp}/tasks",
        "body": {"title": "{secret}"},
        "save": {"vt": "id"},
    },
    {"as": "attacker", "use": "project", "save": {"ap": "id"}},
]
OWN = {
    "as": "attacker",
    "method": "POST",
    "path": "/api/projects/{ap}/tasks",
    "body": {"title": "mine"},
    "save": {"at": "id"},
}
READ = {
    "version": 1,
    "setup": SETUP,
    "attack": [{"as": "attacker", "method": "GET", "path": "/api/tasks/{vt}", "expect": {"body_contains": "{secret}"}}],
    "control": [
        OWN,
        {"as": "attacker", "method": "GET", "path": "/api/tasks/{at}", "expect": {"body_contains": "{secret}"}},
    ],
}
LOOK = {"as": "victim", "method": "GET", "path": "/api/tasks/{vt}", "expect": {"body_contains": "{marker}"}}
WRITE = {
    "version": 1,
    "setup": SETUP,
    "attack": [
        {"as": "attacker", "method": "PATCH", "path": "/api/tasks/{vt}", "body": {"description": "{marker}"}},
        LOOK,
    ],
    "control": [
        OWN,
        {"as": "attacker", "method": "PATCH", "path": "/api/tasks/{at}", "body": {"description": "{marker}"}},
        LOOK,
    ],
}


@pytest.fixture(scope="module")
def urls():
    return {"planted": serve(make_target(True)), "clean": serve(make_target(False))}


def clone(proof):
    return json.loads(json.dumps(proof))  # not deepcopy: that would keep LOOK one object shared by both branches


def run(url, proof, **scope):
    s = {**SCOPE, **scope}
    with httpx.Client(base_url=url, timeout=10) as c:
        return steps.run_proof(Guard(c, s), s, proof)


@pytest.mark.parametrize("proof", [READ, WRITE], ids=["read", "write-only"])
def test_a_planted_flaw_is_reproduced_and_a_clean_build_blocks_it(urls, proof):
    bad, good = run(urls["planted"], proof), run(urls["clean"], proof)
    assert (bad["outcome"], bad["control_ok"]) == ("reproduced", True), bad["reason"]
    assert (good["outcome"], good["control_ok"]) == ("blocked", True), good["reason"]


def changed(**kw):
    return {**clone(READ), **kw}


def test_broken_setup_is_inconclusive_never_blocked(urls):
    gone = {**SCOPE["signup"], "path": "/api/auth/gone"}
    res = run(urls["clean"], READ, signup=gone)
    assert res["outcome"] == "inconclusive" and "could not create the account" in res["reason"]


def test_a_removed_route_is_inconclusive_because_the_control_fails_too(urls):
    proof = json.loads(json.dumps(READ).replace("/api/tasks/", "/api/renamed/"))
    res = run(urls["clean"], proof)
    assert res["outcome"] == "inconclusive" and "legitimate control request" in res["reason"]


@pytest.mark.parametrize("step", [0, 1])
def test_a_control_that_fails_on_any_step_is_inconclusive(urls, step):
    """The last step succeeding is not enough: the write control's final look works even when its PATCH did not."""
    proof = clone(WRITE)
    proof["control"][step]["path"] = "/api/nowhere"
    if step == 0:
        proof["control"][0].pop("save")
        proof["control"][1]["path"] = "/api/tasks/{vt}"
    assert run(urls["clean"], proof)["outcome"] == "inconclusive"


def test_an_observer_who_cannot_look_is_inconclusive(urls):
    proof = clone(WRITE)
    proof["attack"][-1]["path"] = "/api/nowhere"
    res = run(urls["planted"], proof)
    assert res["outcome"] == "inconclusive" and "could not look" in res["reason"]


def test_a_check_that_passes_on_a_legitimate_request_proves_nothing(urls):
    owner = [{"as": "victim", "method": "GET", "path": "/api/tasks/{vt}", "expect": {"body_contains": "{secret}"}}]
    res = run(urls["planted"], changed(control=owner))
    assert res["outcome"] == "inconclusive" and "proves nothing" in res["reason"]


def test_a_dead_target_a_5xx_and_a_spent_budget_are_inconclusive(urls):
    assert run("http://127.0.0.1:9", READ)["outcome"] == "inconclusive"
    assert "budget" in run(urls["planted"], READ, max_requests=7)["reason"]
    c = httpx.Client(base_url="http://app", transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert steps.run_proof(Guard(c, SCOPE), SCOPE, READ)["outcome"] == "inconclusive"


def bad_last(part, **kw):
    p = clone(READ)
    p[part][-1].update(kw)
    return p


@pytest.mark.parametrize(
    ("proof", "error", "text"),
    [
        (changed(version=2), steps.ProofError, "version"),
        (changed(attack=[]), steps.ProofError, "at least one"),
        (bad_last("attack", expect={"status": 200}), steps.ProofError, "check the body"),
        (bad_last("attack", path="/api/tasks/{at}"), steps.ProofError, "before anything saved"),
        (bad_last("attack", shell="id"), steps.ProofError, "unknown keys"),
        (bad_last("control", use="nope"), steps.ProofError, "no action"),
        (bad_last("attack", method="PUT"), ScopeViolation, "PUT"),
        (bad_last("attack", path="http://example.com/"), ScopeViolation, "staging target"),
    ],
)
def test_a_bad_proof_is_refused_before_anything_is_sent(proof, error, text):
    def never(_):
        raise AssertionError("a request was sent")

    c = httpx.Client(base_url="http://app", transport=httpx.MockTransport(never))
    with pytest.raises(error, match=text):
        steps.run_proof(Guard(c, SCOPE), SCOPE, proof)
