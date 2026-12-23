"""Turn a discovered operation into a proof document (Security Lab, phase 1).

The campaign's recon and probes find operations that take another user's object by id and answer when they should
not. This builds the declarative proof that steps.py runs: the victim makes an object, the attacker reaches it, and
the control is the attacker doing the same to their own object. One operation, one proof, one finding, so several
flaws are never merged into one.

The shapes, each its own class and finding (see `proofs_for`), none of them an exploit payload — every request is
well formed, and what makes it an attack is who sends it, or that no one did:

  access-control       reading (GET) or changing (PATCH, PUT) another user's object by its id, and deleting it
                       (DELETE). A delete cannot be seen on the object itself, which is gone: the owner reads the
                       object's collection instead and the proof watches whether their secret disappeared.
  list-leak            a collection route (GET on a list) that answers with another user's rows, not only the
                       caller's. Proven on a parented collection, where the control is the attacker's own collection.
  cross-tenant-create  creating (POST) an object under another user's parent; the owner then sees it appear.
  privilege-escalation a plain member of a shared project reaching an owner-only action within it (needs a `roles`
                       section in the scope that says how to invite the attacker in and which ops are owner-only).
  signed-out           any of the above reached with no credentials at all (CWE-306 missing authentication): the
                       attacking request is made anonymous, the observing owner and the control stay signed in.

One operation can yield several of these, so a route's flaws are never merged into one finding.
"""

from __future__ import annotations

import copy
import re

PARAM = re.compile(r"\{([a-z_]+)\}")
CWE = "CWE-639"
READS, WRITES, DELETES = ("GET",), ("PATCH", "PUT"), ("DELETE",)


def _object_action(scope: dict, param: str) -> str | None:
    """A scope action whose `save` fills `param` (e.g. create a task, saving its id as the path's {task_id})."""
    for name, act in (scope.get("actions") or {}).items():
        if param in (act.get("save") or {}):
            return name
    return None


def _needs(step: dict) -> set[str]:
    return set(PARAM.findall(str(step.get("path", "")) + str(step.get("body") or ""))) - {"secret", "marker", "run"}


def _make(scope: dict, who: str, name: str, save_as: str, body: dict | None = None) -> list[dict]:
    """The steps `who` runs to create one object with action `name`: its prerequisites first (a task needs a project
    to live in), each made by the same person, then the object itself, its id saved as `save_as`."""
    actions = scope["actions"]
    order: list[str] = []

    def visit(n: str, seen: tuple[str, ...]) -> None:
        if n in seen:
            raise ValueError(f"the scope's actions depend on each other in a loop: {' -> '.join((*seen, n))}")
        for var in sorted(_needs(actions[n])):
            dep = _object_action(scope, var)
            if dep is None:
                raise ValueError(f"no scope action saves {{{var}}}, which action {n!r} needs")
            visit(dep, (*seen, n))
        if n not in order:
            order.append(n)

    visit(name, ())
    steps = [{"as": who, "use": n} for n in order[:-1]]
    last: dict = {"as": who, "use": name, "save": {save_as: actions[name]["save"][_param_of(actions[name])]}}
    if body is not None:
        last["body"] = body
    return [*steps, last]


def _param_of(action: dict) -> str:
    [(param, _)] = action["save"].items()  # an object-making action saves exactly one id
    return param


def _secret_field(scope: dict, action_name: str | None) -> str:
    """The field a proof hides its secret in, per kind of object: a project or task uses `description`, a comment
    uses `body`. An action may override the scope-wide default with its own `secret_field`."""
    act = (scope.get("actions") or {}).get(action_name or "", {})
    return act.get("secret_field") or scope.get("secret_field", "description")


def access_control_proof(op: dict, scope: dict) -> dict | None:
    """A proof that `op`, naming another user's object by id, is reachable without owning that object.

    `op` is {method, path, params}. Returns None (the campaign skips the op, it never guesses) when the path does not
    have exactly one id, the method is out of phase 1 or the scope, or the scope does not say how to make the object.
    """
    params = op.get("params") or PARAM.findall(op["path"])
    method = op["method"].upper()
    if len(params) != 1 or method not in READS + WRITES + DELETES or method not in scope.get("allowed_methods", []):
        return None
    if _collection_action(scope, op["path"]) is not None:
        return None  # a collection route (its one id is a parent, not the object): list_proof / create_proof own it
    param = params[0]
    make = _object_action(scope, param)
    if make is None:
        return None
    action = scope["actions"][make]
    field = _secret_field(scope, make)
    with_secret = {**(action.get("body") or {}), field: "{secret}"}  # keep the fields the object needs (a title)

    def at(who_var: str) -> str:
        return op["path"].replace("{" + param + "}", "{" + who_var + "}")

    look = {"as": "victim", "method": "GET", "path": at("victim"), "expect": {"body_contains": "{secret}"}}
    if method in DELETES:
        # A deleted object cannot be read back, so the owner watches its collection (the path that makes the object
        # is also where its kind is listed). The attacker's own object is created first, so the collection path's
        # parent id in context is the victim's at observation time.
        collection = action["path"]
        gone = {"expect": {"body_excludes": "{secret}"}}
        setup = [
            *_make(scope, "attacker", make, "mine"),
            *_make(scope, "victim", make, "victim", with_secret),
            # The owner sees their secret in the collection while the object exists. Without this, a collection that
            # never shows the field would make a refused delete look the same as one that went through.
            {"as": "victim", "method": "GET", "path": collection, "expect": {"body_contains": "{secret}"}},
        ]
        attack = [{"as": "attacker", "method": "DELETE", "path": at("victim")},
                  {"as": "victim", "method": "GET", "path": collection, **gone}]  # fmt: skip
        control = [{"as": "attacker", "method": "DELETE", "path": at("mine")},
                   {"as": "victim", "method": "GET", "path": collection, **gone}]  # fmt: skip
    elif method in WRITES:
        # PUT replaces the object, so it needs every field the object has; PATCH sends only what changes.
        def body(value: str) -> dict:
            return {**(action.get("body") or {}), field: value} if method == "PUT" else {field: value}

        setup = [
            *_make(scope, "victim", make, "victim"),
            # First prove the observation can see a change at all: the owner makes one and reads it back. Without
            # this, a route that answers 200 and quietly ignores the field would look like a route that refused.
            {"as": "victim", "method": method, "path": at("victim"), "body": body("{marker}")},
            {"as": "victim", "method": "GET", "path": at("victim"), "expect": {"body_contains": "{marker}"}},
            *_make(scope, "attacker", make, "mine"),
        ]
        attack = [{"as": "attacker", "method": method, "path": at("victim"), "body": body("{secret}")}, look]
        control = [{"as": "attacker", "method": method, "path": at("mine"), "body": body("{secret}")}, look]
    else:
        watch = {"expect": {"body_contains": "{secret}"}}
        setup = [
            *_make(scope, "victim", make, "victim", with_secret),
            # The owner reads their own object here first. If this route never shows the secret even to the person
            # it belongs to, the attack proves nothing, and the proof says inconclusive instead of "blocked".
            {"as": "victim", "method": "GET", "path": at("victim"), **watch},
            *_make(scope, "attacker", make, "mine"),
        ]
        attack = [{"as": "attacker", "method": "GET", "path": at("victim"), **watch}]
        control = [{"as": "attacker", "method": "GET", "path": at("mine"), **watch}]

    return {
        "version": 1,
        "class": "access-control",
        "op": f"{method} {op['path']}",
        "cwe": CWE,
        "setup": setup,
        "attack": attack,
        "control": control,
    }


# ---------------------------------------------------------------------------------------------------- shared

def _shape(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path).rstrip("/") or "/"


def _order(scope: dict, name: str) -> list[str]:
    """The scope actions to run, in order, to build `name`: every prerequisite first (a task needs a project), then
    it. Raises if the actions depend on each other in a loop or one needs an id no action makes."""
    actions = scope["actions"]
    order: list[str] = []

    def visit(n: str, seen: tuple[str, ...]) -> None:
        if n in seen:
            raise ValueError(f"the scope's actions depend on each other in a loop: {' -> '.join((*seen, n))}")
        for var in sorted(_needs(actions[n])):
            dep = _object_action(scope, var)
            if dep is None:
                raise ValueError(f"no scope action saves {{{var}}}, which action {n!r} needs")
            visit(dep, (*seen, n))
        if n not in order:
            order.append(n)

    visit(name, ())
    return order


def _chain(scope: dict, who: str, name: str, prefix: str, leaf_body: dict | None = None) -> tuple[list[dict], dict]:
    """Steps for `who` to build action `name` and every prerequisite, each saving its id as `{prefix}{param}` so a
    parent's id stays reachable after another account's chain overwrites the scope action's own name. Returns the
    steps and {param: saved-name}, so a later step can point a path at the parent `who` just made."""
    actions = scope["actions"]
    saved: dict[str, str] = {}
    steps: list[dict] = []
    for n in _order(scope, name):
        act = actions[n]
        param = _param_of(act)
        step = {
            "as": who,
            "method": act["method"].upper(),
            "path": _remap(act["path"], saved),
            "save": {f"{prefix}{param}": act["save"][param]},
        }
        body = leaf_body if (n == name and leaf_body is not None) else act.get("body")
        if body:
            step["body"] = dict(body)
        steps.append(step)
        saved[param] = f"{prefix}{param}"
    return steps, saved


def _remap(path: str, saved: dict) -> str:
    """Point `path`'s parameters at the ids a chain saved: {project_id} -> {vproject_id}."""
    for param, as_saved in saved.items():
        path = path.replace("{" + param + "}", "{" + as_saved + "}")
    return path


def _collection_action(scope: dict, path: str) -> str | None:
    """The action whose create path has the same shape as this collection route, i.e. the kind of object the route
    lists or accepts: POST /projects/{}/tasks and GET /projects/{}/tasks are the same collection."""
    want = _shape(path)
    for name, act in (scope.get("actions") or {}).items():
        if _shape(act["path"]) == want:
            return name
    return None


def _parents(scope: dict, who: str, params: list[str], prefix: str) -> tuple[list[dict] | None, dict]:
    """Build, for `who`, each object the given path parameters name (a task's {project_id} is a project). Returns
    (steps, {param: saved}), or (None, {}) when the scope cannot make one of them."""
    steps: list[dict] = []
    saved: dict = {}
    for param in params:
        make = _object_action(scope, param)
        if make is None:
            return None, {}
        chain, s = _chain(scope, who, make, prefix)
        for st in chain:
            if st not in steps:
                steps.append(st)
        saved.update(s)
    return steps, saved


# ---------------------------------------------------------------------------------------------------- list leak

def list_proof(op: dict, scope: dict) -> dict | None:
    """A collection route that should show only the caller's rows but shows another user's. The victim makes an
    object holding the secret; the attacker lists the collection and the secret is in the answer. The control is the
    attacker listing their own collection, which works and holds nothing secret (CWE-639, broken object-level
    authorization on a list). Only parented collections (GET /projects/{id}/tasks), where the control is a real
    second collection; a parentless global list has no legitimate counterpart that shows nothing, so it is skipped.
    """
    method = op["method"].upper()
    params = op.get("params") or PARAM.findall(op["path"])
    if method != "GET" or "GET" not in scope.get("allowed_methods", []) or not params:
        return None
    make = _collection_action(scope, op["path"])
    if make is None:
        return None
    action = scope["actions"][make]
    field = _secret_field(scope, make)
    with_secret = {**(action.get("body") or {}), field: "{secret}"}
    vsetup, vsaved = _chain(scope, "victim", make, "v", with_secret)
    asetup, asaved = _chain(scope, "attacker", make, "a")
    watch = {"expect": {"body_contains": "{secret}"}}
    # The owner reads their own collection first. If this list never shows the secret field even to the person it
    # belongs to, the attack proves nothing, so the proof says inconclusive instead of a false "blocked".
    owner_sees = {"as": "victim", "method": "GET", "path": _remap(op["path"], vsaved), **watch}
    return {
        "version": 1,
        "class": "list-leak",
        "op": f"{method} {op['path']}",
        "cwe": CWE,
        "setup": [*vsetup, owner_sees, *asetup],
        "attack": [{"as": "attacker", "method": "GET", "path": _remap(op["path"], vsaved), **watch}],
        "control": [{"as": "attacker", "method": "GET", "path": _remap(op["path"], asaved), **watch}],
    }


# ------------------------------------------------------------------------------------------- cross-tenant create

def create_proof(op: dict, scope: dict) -> dict | None:
    """Creating an object under another user's parent. The attacker posts into the victim's collection; the owner then
    sees the attacker's secret in their own collection (read back at the same path). The control is the attacker
    posting into a parent they own, after which the victim's collection still holds nothing of the attacker's. A
    top-level create (no parent in the path) has no foreign parent to abuse and is skipped (CWE-639)."""
    method = op["method"].upper()
    params = op.get("params") or PARAM.findall(op["path"])
    if method != "POST" or not {"POST", "GET"} <= set(scope.get("allowed_methods", [])) or not params:
        return None
    make = _collection_action(scope, op["path"])
    if make is None:
        return None
    action = scope["actions"][make]
    field = _secret_field(scope, make)
    body = {**(action.get("body") or {}), field: "{secret}"}
    vsetup, vsaved = _parents(scope, "victim", params, "v")
    asetup, asaved = _parents(scope, "attacker", params, "a")
    if vsetup is None or asetup is None:
        return None
    at_victim = _remap(op["path"], vsaved)
    look = {"as": "victim", "method": "GET", "path": at_victim, "expect": {"body_contains": "{secret}"}}
    # Prove the collection echoes the field: the owner creates their own item and reads it back. Without this, a
    # route that stores the field but omits it from the collection would make a refused create look "blocked".
    marker_body = {**(action.get("body") or {}), field: "{marker}"}
    owner_proves = [
        {"as": "victim", "method": "POST", "path": at_victim, "body": marker_body},
        {"as": "victim", "method": "GET", "path": at_victim, "expect": {"body_contains": "{marker}"}},
    ]
    return {
        "version": 1,
        "class": "cross-tenant-create",
        "op": f"{method} {op['path']}",
        "cwe": CWE,
        "setup": [*vsetup, *owner_proves],
        "attack": [{"as": "attacker", "method": "POST", "path": at_victim, "body": body}, look],
        "control": [
            *asetup,
            {"as": "attacker", "method": "POST", "path": _remap(op["path"], asaved), "body": body},
            look,
        ],
    }


# ------------------------------------------------------------------------------------------ privilege escalation

def role_proof(op: dict, scope: dict) -> dict | None:
    """A plain member of a shared project reaching an owner-only action (not a different account: a lower role within
    the same project). The attacker is invited in as a member, then runs the owner-only change; the owner reads the
    effect back. The control is the attacker making the same change to a project they own, which is allowed and
    changes only their own (CWE-269). Driven by a `roles` section in the scope; only a PATCH-style owner-only op on
    the resource itself is generated here, because its effect is read straight back from the resource."""
    roles = scope.get("roles")
    method = op["method"].upper()
    params = op.get("params") or PARAM.findall(op["path"])
    if not roles or method not in ("PATCH", "PUT") or method not in scope.get("allowed_methods", []):
        return None
    if "GET" not in scope.get("allowed_methods", []) or f"{method} {op['path']}" not in roles.get("owner_only", []):
        return None
    resource = roles["resource"]
    if params != [resource]:
        return None
    make = _object_action(scope, resource)
    if make is None:
        return None
    field = _secret_field(scope, make)
    invite = roles["invite"]
    vchain, vsaved = _chain(scope, "victim", make, "v")
    achain, asaved = _chain(scope, "attacker", make, "a")  # also forces the attacker account to exist for the invite
    at_victim, at_own = _remap(op["path"], vsaved), _remap(op["path"], asaved)
    invite_step = {
        "as": "victim",
        "method": invite["method"].upper(),
        "path": _remap(invite["path"], vsaved),
        "body": dict(invite["body"]),
    }
    def see(token: str) -> dict:
        return {"as": "victim", "method": "GET", "path": at_victim, "expect": {"body_contains": token}}

    attack_change = {"as": "attacker", "method": method, "path": at_victim, "body": {field: "{secret}"}}
    control_change = {"as": "attacker", "method": method, "path": at_own, "body": {field: "{secret}"}}
    return {
        "version": 1,
        "class": "privilege-escalation",
        "op": f"{method} {op['path']}",
        "cwe": "CWE-269",
        "setup": [
            *vchain,
            *achain,
            invite_step,
            # Prove the owner-only change is visible at all: the owner makes one and reads it back. Without this, a
            # route that answers 200 and ignores the field would look the same as one that refused the member.
            {"as": "victim", "method": method, "path": at_victim, "body": {field: "{marker}"}},
            see("{marker}"),
        ],
        "attack": [attack_change, see("{secret}")],
        "control": [control_change, see("{secret}")],
    }


# ------------------------------------------------------------------------------------------------- signed out

def signed_out_proof(op: dict, scope: dict) -> dict | None:
    """The same resource reached with no credentials at all. Built from whichever of the shapes above applies by
    making only the attacking request anonymous; the observing owner and the whole control stay signed in, so a
    route that still demands a token comes out `blocked`, not `inconclusive` (CWE-306, missing authentication)."""
    base = access_control_proof(op, scope) or list_proof(op, scope) or create_proof(op, scope)
    if base is None:
        return None
    anon = copy.deepcopy(base)
    attacker_is = anon["attack"][0]["as"]
    for step in anon["attack"]:
        if step["as"] == attacker_is:
            step["as"] = "anonymous"
    anon["class"] = "signed-out"
    anon["cwe"] = "CWE-306"
    return anon


# ------------------------------------------------------------------------------------------------- dispatch

def _declared_proofs(op: dict, scope: dict) -> list[dict]:
    """Proofs written out by hand in scope.yaml for this operation (deep-copied so callers can fill them in).

    Some shapes are app-specific — a members list leaks a member's email, not a {secret} field; a comment can be
    forged onto another author — and no generator can derive them. A declared proof is the same document a
    generator would build (version, class, op, cwe, setup/attack/control), only hand-written, so run, verify,
    store and retest need no special case.
    """
    key = f"{op['method']} {op['path']}"
    return [copy.deepcopy(p) for p in scope.get("proofs", []) if p.get("op") == key]


def browser_proofs_for(op: dict | None, scope: dict) -> list[dict]:
    """The scope's browser proofs (cross-site scripting, redteam/browser.py) for this operation, or all of them when
    `op` is None. Kept apart from `proofs_for`: they need a frontend and a real browser, which not every staging has,
    and a proof with a `view` is not an HTTP proof the step engine can run."""
    key = None if op is None else f"{op['method']} {op['path']}"
    return [copy.deepcopy(p) for p in scope.get("browser_proofs") or [] if key is None or p.get("op") == key]


def proofs_for(op: dict, scope: dict) -> list[dict]:
    """Every attack shape that applies to this operation, each a proof of its own so each is its own finding.

    A hand-written proof in scope.yaml replaces the generated proof of the same (class, op) — so an app-specific
    proof can stand in for a generated one that would always be inconclusive — and adds any class a generator does
    not cover for this operation.
    """
    out: list[dict] = []
    for generator in (access_control_proof, list_proof, create_proof, role_proof, signed_out_proof):
        proof = generator(op, scope)
        if proof is not None:
            out.append(proof)
    declared = _declared_proofs(op, scope)
    if declared:
        by_key: dict[tuple[str, str], dict] = {(p["class"], p["op"]): p for p in out}
        for d in declared:
            by_key[(d["class"], d["op"])] = d
        out = list(by_key.values())
    return out
