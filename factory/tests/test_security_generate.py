"""Security Lab phase 1: a discovered operation becomes a proof. One op, one proof, one finding; write-only flaws are
proven on their own (they used to be lost), and an op the scope can't set up is skipped rather than guessed."""

import json

import httpx
import pytest
from test_phase7 import make_target, serve

from swfactory.redteam import generate, steps
from swfactory.redteam.probes import Guard

SCOPE = {
    "allowed_methods": ["GET", "POST", "PATCH"],
    "max_requests": 300,
    "max_rps": 10000,
    "signup": {
        "path": "/api/auth/register",
        "token": "access_token",
        "body": {"email": "{who}-{run}@example.com", "name": "{who}", "password": "pw-{run}"},
    },
    "actions": {
        "project": {"method": "POST", "path": "/api/projects", "body": {"name": "P"}, "save": {"project_id": "id"}},
        "task": {
            "method": "POST",
            "path": "/api/projects/{project_id}/tasks",
            "body": {"title": "T"},
            "save": {"task_id": "id"},
        },
    },
}


@pytest.fixture(scope="module")
def urls():
    return {"planted": serve(make_target(True)), "clean": serve(make_target(False))}


@pytest.fixture(scope="module")
def ops(urls):
    doc = httpx.get(urls["clean"] + "/openapi.json").json()
    return [
        {"method": m.upper(), "path": p, "params": generate.PARAM.findall(p)}
        for p, item in doc["paths"].items()
        for m in item
    ]


def prove(url, proof):
    with httpx.Client(base_url=url, timeout=10) as c:
        return steps.run_proof(Guard(c, SCOPE), SCOPE, proof)


def proofs(ops):
    return {p["op"]: p for p in (generate.access_control_proof(o, SCOPE) for o in ops) if p}


def test_only_phase_one_shapes_become_proofs(ops):
    assert set(proofs(ops)) == {
        "GET /api/projects/{project_id}",
        "GET /api/tasks/{task_id}",
        "PATCH /api/tasks/{task_id}",
    }


@pytest.mark.parametrize("op", ["GET /api/tasks/{task_id}", "PATCH /api/tasks/{task_id}"], ids=["read", "write-only"])
def test_each_planted_flaw_is_proven_and_the_clean_build_blocks_it(urls, ops, op):
    p = proofs(ops)[op]
    bad, good = prove(urls["planted"], p), prove(urls["clean"], p)
    assert bad["outcome"] == "reproduced" and bad["control_ok"], bad["reason"]
    assert good["outcome"] == "blocked" and good["control_ok"], good["reason"]


def test_a_route_that_checks_ownership_is_never_a_false_positive(urls, ops):
    p = proofs(ops)["GET /api/projects/{project_id}"]
    assert prove(urls["planted"], p)["outcome"] == "blocked"  # the planted build still guards projects


def test_prerequisites_are_made_by_the_same_person_in_order(ops):
    setup = proofs(ops)["GET /api/tasks/{task_id}"]["setup"]
    assert [(s["as"], s.get("use") or s["method"]) for s in setup] == [
        ("victim", "project"),
        ("victim", "task"),
        ("victim", "GET"),  # the owner reads their own task first: the observation has to work before it can fail
        ("attacker", "project"),
        ("attacker", "task"),
    ]
    assert setup[1]["body"] == {"title": "T", "description": "{secret}"}  # the title the task needs is kept
    assert setup[2]["expect"] == {"body_contains": "{secret}"}


def test_a_write_proof_first_proves_the_owner_can_see_a_change(ops):
    setup = proofs(ops)["PATCH /api/tasks/{task_id}"]["setup"]
    assert [(s["as"], s.get("use") or s["method"]) for s in setup] == [
        ("victim", "project"),
        ("victim", "task"),
        ("victim", "PATCH"),  # the owner changes their own task
        ("victim", "GET"),  # and reads the change back, so a 200 that ignores the field cannot read as "refused"
        ("attacker", "project"),
        ("attacker", "task"),
    ]
    assert setup[2]["body"] == {"description": "{marker}"} and setup[3]["expect"] == {"body_contains": "{marker}"}


def test_an_op_the_scope_cannot_set_up_is_skipped_not_guessed():
    op = {"method": "GET", "path": "/api/invoices/{invoice_id}", "params": ["invoice_id"]}
    assert generate.access_control_proof(op, SCOPE) is None
    assert generate.access_control_proof({**op, "method": "DELETE"}, SCOPE) is None


def test_a_loop_in_the_scope_actions_is_reported():
    loop = json.loads(json.dumps(SCOPE))
    loop["actions"]["project"]["path"] = "/api/tasks/{task_id}/projects"
    with pytest.raises(ValueError, match="loop"):
        generate.access_control_proof({"method": "GET", "path": "/api/tasks/{task_id}"}, loop)
